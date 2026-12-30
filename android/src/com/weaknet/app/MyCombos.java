package com.weaknet.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * 弱网组合：把几支场景（内置预设 / 自定义）排好队、每段给个时长，点一下按顺序自动播放。
 *
 * 一次「地铁通勤」本来就是好几段网络（进站 5G → 隧道掉 4G 弱网 → 站间断一下），
 * 手动跟着点不现实，所以排好队存下来，选中后由 {@link WeakNet#selectCombo} 推进。
 *
 * 存储方式与 {@link MyPresets} 一致（同一个 weaknet SharedPreferences、不同 key）：
 * 读改写都由系统保证原子性，不用处理并发写半个文件的问题。
 */
public class MyCombos {
    /**
     * 一段：哪支场景 + 跑多久。分/秒至少一个大于 0（见 {@link ComboPlan#hasDur}）。
     *
     * 字段与 copy 语义都放在纯数据的 {@link ComboStep} 里，这里只是继承一层，
     * 好让 ComboPlan 能在 PC 上跑单测（见 ComboStep 的说明）。
     */
    public static final class Step extends ComboStep {
        public Step() {
            super();
        }

        public Step(String key, int minutes, int seconds) {
            super(key, minutes, seconds);
        }

        @Override
        public Step copy() {
            return new Step(key, minutes, seconds);
        }

        @Override
        public Step blank() {
            return new Step();
        }
    }

    /** 下拉显示标签（与桌面 wn_preset.CL_METRIC_LABELS 同文案、同 CL_METRICS 顺序） */
    public static String[] metricLabels() {
        String[] out = new String[SpecGen.CL_METRICS.length];
        for (int i = 0; i < out.length; i++) out[i] = metricLabel(SpecGen.CL_METRICS[i]);
        return out;
    }

    public static String metricLabel(String metric) {
        if ("rtt_ms".equals(metric)) return "RTT 耗时 (rtt_ms)";
        if ("loss_hits".equals(metric)) return "丢包次数 (loss_hits)";
        if ("fault_count".equals(metric)) return "故障次数 (fault_count)";
        if ("jitter_ms".equals(metric)) return "抖动 (jitter_ms)";
        if ("throughput_kbps".equals(metric)) return "下行吞吐 (throughput_kbps)";
        return String.valueOf(metric);
    }

    public static String metricLabelToCode(String label) {
        for (String m : SpecGen.CL_METRICS) if (metricLabel(m).equals(label)) return m;
        return label == null ? "" : label;   // 兼容直接传代码
    }

    public static String[] actionLabels() {
        String[] out = new String[SpecGen.CL_ACTIONS.length];
        for (int i = 0; i < out.length; i++) out[i] = actionLabel(SpecGen.CL_ACTIONS[i]);
        return out;
    }

    public static String actionLabel(String action) {
        if ("next".equals(action)) return "跳下一段 (next)";
        if ("stop".equals(action)) return "停止 (stop)";
        return String.valueOf(action);
    }

    public static String actionLabelToCode(String label) {
        for (String a : SpecGen.CL_ACTIONS) if (actionLabel(a).equals(label)) return a;
        return label == null ? "" : label;
    }

    /** 闭环条件触发：满足实测阈值就跳下一段 / 停下（字段与 spec.json 的 closed_loop 对齐） */
    public static final class Trigger {
        public String metric = "rtt_ms";
        public String op = ">=";
        public double threshold = 0;
        public String action = "next";
        public int windowSec = SpecGen.CL_WINDOW_SEC;
        public int minSamples = SpecGen.CL_MIN_SAMPLES;
        public int cooldownSec = SpecGen.CL_COOLDOWN_SEC;

        public Trigger copy() {
            Trigger t = new Trigger();
            t.metric = metric; t.op = op; t.threshold = threshold; t.action = action;
            t.windowSec = windowSec; t.minSamples = minSamples; t.cooldownSec = cooldownSec;
            return t;
        }

        /** 按规格白名单收敛；非法值返回 null，老组合没有此项时保持四字段结构 */
        public static Trigger from(JSONObject o) {
            if (o == null) return null;
            Trigger t = new Trigger();
            t.metric = o.optString("metric", "");
            t.op = o.optString("op", "");
            t.action = o.optString("action", "next");
            if (!valid(t.metric, t.op, t.action)) return null;
            t.threshold = o.optDouble("threshold", -1);
            if (!validThreshold(t.threshold)) return null;
            t.windowSec = clamp(o.optInt("window_sec", t.windowSec), 1, 3600, t.windowSec);
            int minDef = o.has("min_samples") ? t.minSamples : defaultMinSamples(t.threshold, t.op);
            t.minSamples = clamp(o.optInt("min_samples", minDef), 1, 100, minDef);
            t.cooldownSec = clamp(o.optInt("cooldown_sec", t.cooldownSec), 0, 600, t.cooldownSec);
            return t;
        }

        /** 未显式传 min_samples 时的默认值（与桌面 wn_preset.default_min_samples 同口径） */
        public static int defaultMinSamples(double threshold, String op) {
            if (">=".equals(op) && !Double.isNaN(threshold)
                    && !Double.isInfinite(threshold) && threshold >= 0) {
                int v = (int) Math.ceil(threshold);
                if (v < 1) v = 1;
                return Math.min(SpecGen.CL_MIN_SAMPLES, v);
            }
            return SpecGen.CL_MIN_SAMPLES;
        }

        /** 三个字段都要各自命中白名单；任一命中就放行会让非法规则存进去却永不触发 */
        static boolean valid(String metric, String op, String action) {
            if (!in(metric, SpecGen.CL_METRICS)) return false;
            if (!in(op, SpecGen.CL_OPS)) return false;
            return in(action, SpecGen.CL_ACTIONS);
        }

        /** 阈值必须是 0-1000000 的有限数：NaN 与比较恒为 false，存进去就是死规则 */
        public static boolean validThreshold(double v) {
            return !Double.isNaN(v) && !Double.isInfinite(v) && v >= 0 && v <= 1000000;
        }

        private static boolean in(String value, String[] allowed) {
            if (value == null) return false;
            for (String v : allowed) if (v.equals(value)) return true;
            return false;
        }

        private static int clamp(int v, int lo, int hi, int dflt) {
            if (v < lo) return lo;
            if (v > hi) return hi;
            return v;
        }

        public JSONObject toJson() {
            JSONObject o = new JSONObject();
            try {
                o.put("metric", metric); o.put("op", op); o.put("threshold", threshold);
                o.put("action", action); o.put("window_sec", windowSec);
                o.put("min_samples", minSamples); o.put("cooldown_sec", cooldownSec);
            } catch (Exception e) {
                // ignore
            }
            return o;
        }

        /** 规则的一行说明（与桌面 combo_trigger_text 同格式）：RTT >= 300.0 → 下一段 */
        public String text() {
            String m = "rtt_ms".equals(metric) ? "RTT"
                    : ("loss_hits".equals(metric) ? "丢包次数"
                    : ("fault_count".equals(metric) ? "故障次数"
                    : ("jitter_ms".equals(metric) ? "抖动"
                    : ("throughput_kbps".equals(metric) ? "下行吞吐" : metric))));
            return m + " " + op + " " + threshold + " → "
                    + ("next".equals(action) ? "下一段" : "停止");
        }
    }

    public static final class Item {
        public String id;
        public String name;
        public boolean loop;
        public List<Step> steps = new ArrayList<Step>();
        public Trigger trigger;

        /** 播放要用快照：存档随时可能被删改，拿着原对象跑会遇到半改状态 */
        public Item copy() {
            Item it = new Item();
            it.id = id;
            it.name = name;
            it.loop = loop;
            it.trigger = trigger == null ? null : trigger.copy();
            for (Step s : steps) it.steps.add(s.copy());
            return it;
        }
    }

    /** presetKey 前缀：与内置预设、"u:&lt;id&gt;" 自定义场景区分开（值与 ComboStep.KEY_PREFIX 相同） */
    public static final String KEY_PREFIX = ComboStep.KEY_PREFIX;

    private static final String PREF = "weaknet";
    private static final String KEY = "user_combos";

    private static volatile Context ctx;

    public static void bind(Context c) {
        if (c != null) ctx = c.getApplicationContext();
        // 两个存储类都已绑好 Context 的位置（MainActivity 与 CtrlServer 都是
        // MyPresets.bind 在前、MyCombos.bind 在后），在这里注入出厂默认最稳：
        // 服务先起、Activity 后起，哪条路径都不会漏。seed 自带标记，重复调用无副作用。
        DefaultItems.seed(c);
    }

    public static List<Item> load() {
        List<Item> out = new ArrayList<Item>();
        String raw = read();
        if (raw == null || raw.length() == 0) return out;
        try {
            JSONArray a = new JSONArray(raw);
            List<String> seen = new ArrayList<String>();
            for (int i = 0; i < a.length(); i++) {
                JSONObject o = a.optJSONObject(i);
                if (o == null) continue;
                String name = NameLimit.clean(o.optString("name", ""), "");
                if (name.length() == 0) continue;
                Item it = new Item();
                it.id = o.optString("id", "");
                if (it.id.length() == 0) it.id = newId();
                it.name = name;
                it.loop = o.optBoolean("loop", false);
                it.trigger = Trigger.from(o.optJSONObject("trigger"));
                JSONArray ss = o.optJSONArray("steps");
                List<Step> raw2 = new ArrayList<Step>();
                if (ss != null) {
                    for (int j = 0; j < ss.length(); j++) {
                        JSONObject so = ss.optJSONObject(j);
                        if (so == null) continue;
                        Step s = new Step();
                        s.key = so.optString("key", "").trim();
                        s.minutes = so.optInt("minutes", 0);
                        s.seconds = so.optInt("seconds", 0);
                        raw2.add(s);
                    }
                }
                // 老存档/手改文件可能带着嵌套组合或超上限的段，这里统一收敛掉
                it.steps = ComboPlan.norm(raw2, null);
                if (it.steps.isEmpty()) continue;      // 全被丢掉的组合没必要显示
                // 老存档的超长名字截短后可能撞名，沿用保存时的序号规则
                it.name = NameLimit.unique(seen, name);
                seen.add(it.name);
                out.add(it);
            }
        } catch (Exception e) {
            WeakNet.I.log("error", "读取弱网组合失败：" + e.getMessage());
        }
        return out;
    }

    public static Item find(String id) {
        if (id == null || id.length() == 0) return null;
        for (Item it : load()) {
            if (it.id.equals(id)) return it;
        }
        return null;
    }

    /** 列出引用了不存在自定义场景的段号（1 起）；空列表 = 每段都能解析。
     *  与桌面 wn_preset.combo_missing_refs 同口径，API 与编辑器共用。 */
    public static List<String> missingRefs(List<Step> steps) {
        List<String> bad = new ArrayList<String>();
        if (steps == null) return bad;
        for (int i = 0; i < steps.size(); i++) {
            Step s = steps.get(i);
            String key = s == null || s.key == null ? "" : s.key.trim();
            if (key.startsWith("u:") && MyPresets.find(key.substring(2)) == null) {
                bad.add(String.valueOf(i + 1));
            }
        }
        return bad;
    }

    /**
     * 按名字找（大小写不敏感）——共享时要靠名字判「本地是不是已经有同名组合」，
     * 对方那边的 id 和我们没有可比性。
     */
    public static Item findByName(String name) {
        String target = name == null ? "" : name.trim().toLowerCase();
        if (target.length() == 0) return null;
        for (Item it : load()) {
            if (it.name.trim().toLowerCase().equals(target)) return it;
        }
        return null;
    }

    /**
     * 保存：给了 id 就覆盖那一条，否则新建。重名自动加序号。
     * 段的合法性一律交给 {@link ComboPlan#norm}（丢掉嵌套组合、没填时长的、超上限的）。
     *
     * 归一化后一段都不剩时（全是嵌套组合 / 全是空时长）**不落库**，返回 null。
     * 存一个 0 段的空壳组合毫无意义：播不了、点开是空的，
     * 还会在列表里占一行让人以为排好了。覆盖已有组合时原组合保持不变 ——
     * 传了个空壳不该把人家排好的那支抹掉。
     */
    public static Item save(String id, String name, boolean loop, List<Step> steps) {
        return save(id, name, loop, steps, null);
    }

    /** trigger 传 null 时保留已有组合上的规则，老入口不会把用户配的闭环悄悄抹掉 */
    public static Item save(String id, String name, boolean loop, List<Step> steps,
                            Trigger trigger) {
        return save(id, name, loop, steps, trigger, false);
    }

    /**
     * replaceTrigger=true 时以本次传入的规则为准（传 null 即清空）。
     * 共享的「覆盖 / 另存」走这条：对方那份组合是完整快照，没带规则就不能把本地旧规则留下。
     */
    public static Item save(String id, String name, boolean loop, List<Step> steps,
                            Trigger trigger, boolean replaceTrigger) {
        if (trigger != null && !Trigger.validThreshold(trigger.threshold)) {
            WeakNet.I.log("config", "闭环规则阈值非法，未保存");
            return null;
        }
        List<Item> items = load();
        String nm = NameLimit.clean(name, "弱网组合");

        List<Step> normed = ComboPlan.norm(steps, null);
        if (normed.isEmpty()) {
            WeakNet.I.log("config", "组合「" + nm + "」没有一段可用，未保存");
            return null;
        }

        Item target = null;
        if (id != null && id.length() > 0) {
            for (Item it : items) {
                if (it.id.equals(id)) { target = it; break; }
            }
        }
        if (target == null) {
            target = new Item();
            target.id = newId();
            items.add(target);
        }
        target.name = uniqueName(items, target, nm);
        target.loop = loop;
        target.steps = normed;
        if (replaceTrigger || trigger != null) target.trigger = trigger;
        store(items);
        return target;
    }

    public static boolean delete(String id) {
        if (id == null || id.length() == 0) return false;
        List<Item> items = load();
        List<Item> left = new ArrayList<Item>();
        boolean removed = false;
        for (Item it : items) {
            if (it.id.equals(id)) { removed = true; continue; }
            left.add(it);
        }
        if (removed) store(left);
        return removed;
    }

    public static JSONArray toJsonArray() {
        JSONArray a = new JSONArray();
        try {
            for (Item it : load()) {
                JSONObject o = new JSONObject();
                o.put("id", it.id);
                o.put("name", it.name);
                o.put("loop", it.loop);
                o.put("summary", WeakNet.summaryOf(it));
                JSONArray ss = new JSONArray();
                for (Step s : it.steps) {
                    JSONObject so = new JSONObject();
                    so.put("key", s.key);
                    so.put("minutes", s.minutes);
                    so.put("seconds", s.seconds);
                    ss.put(so);
                }
                o.put("steps", ss);
                if (it.trigger != null) o.put("trigger", it.trigger.toJson());
                a.put(o);
            }
        } catch (Exception e) {
            WeakNet.I.log("error", "序列化弱网组合失败：" + e.getMessage());
        }
        return a;
    }

    public static JSONObject listJson() {
        JSONObject o = new JSONObject();
        try {
            o.put("items", toJsonArray());
        } catch (Exception e) {
            // ignore
        }
        return o;
    }

    private static String uniqueName(List<Item> items, Item self, String name) {
        List<String> others = new ArrayList<String>();
        for (Item it : items) {
            if (it != self) others.add(it.name);
        }
        return NameLimit.unique(others, name);
    }

    private static void store(List<Item> items) {
        Context c = ctx;
        if (c == null) {
            WeakNet.I.log("error", "弱网组合未持久化：尚未绑定 Context");
            return;
        }
        try {
            JSONArray a = new JSONArray();
            for (Item it : items) {
                JSONObject o = new JSONObject();
                o.put("id", it.id);
                o.put("name", it.name);
                o.put("loop", it.loop);
                JSONArray ss = new JSONArray();
                for (Step s : it.steps) {
                    JSONObject so = new JSONObject();
                    so.put("key", s.key);
                    so.put("minutes", s.minutes);
                    so.put("seconds", s.seconds);
                    ss.put(so);
                }
                o.put("steps", ss);
                if (it.trigger != null) o.put("trigger", it.trigger.toJson());
                a.put(o);
            }
            SharedPreferences sp = c.getSharedPreferences(PREF, Context.MODE_PRIVATE);
            sp.edit().putString(KEY, a.toString()).apply();
            FloatWindow.invalidateSceneCache();   // 组合改名/删除后飘窗标题要重新反查
        } catch (Exception e) {
            WeakNet.I.log("error", "保存弱网组合失败：" + e.getMessage());
        }
    }

    private static String read() {
        Context c = ctx;
        if (c == null) return null;
        try {
            return c.getSharedPreferences(PREF, Context.MODE_PRIVATE).getString(KEY, "");
        } catch (Exception e) {
            return null;
        }
    }

    private static String newId() {
        return Long.toHexString(System.nanoTime())
                + Integer.toHexString((int) (Math.random() * 0xffff));
    }
}
