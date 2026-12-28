package com.weaknet.app;

import android.content.Context;
import android.content.SharedPreferences;

import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * 停止态草稿落盘（W4/W12，与 Windows 端 wn_identity.save_draft/load_draft 对齐）。
 *
 * 格式是带版本的可读文本：`1|<preset_key>|k1=v1,k2=v2,...`，存在
 * SharedPreferences「weaknet」的 stopped_draft 键里。版本不符/字段损坏一律
 * 丢弃并清理，绝不让坏存档进引擎；纯 JDK 的编解码不碰 org.json（android.jar 的
 * org.json 是 Stub，纯 JDK 单测跑不了）。
 */
public final class DraftStore {
    private static final String PREF = "weaknet";
    private static final String KEY = "stopped_draft";
    private static final int VERSION = 1;
    private static Context app = null;

    private DraftStore() {}

    /** 与 MyPresets.bind / MyCombos.bind 一起由 MainActivity 调用。 */
    public static synchronized void bind(Context c) {
        app = (c == null ? null : c.getApplicationContext());
    }

    public static String encode(String key, Profile p) {
        if (key == null || key.length() == 0 || key.indexOf('|') >= 0 || p == null) return "";
        if (key.startsWith(MyCombos.KEY_PREFIX)) return "";
        Map<String, Object> m = ProfileSnapshot.of(p);
        StringBuilder sb = new StringBuilder();
        sb.append(VERSION).append('|').append(key).append('|');
        boolean first = true;
        for (String k : SpecGen.PARAM_KEYS) {
            Object v = m.get(k);
            if (!(v instanceof Number)) continue;
            double d = ((Number) v).doubleValue();
            if (Double.isNaN(d) || Double.isInfinite(d)) continue;
            if (!first) sb.append(',');
            first = false;
            sb.append(k).append('=').append(String.format(Locale.US, "%.6f", d));
        }
        return sb.toString();
    }

    /** 解码：返回 {key, Profile}；版本不符/损坏返回 null。 */
    public static Map<String, Object> decode(String raw) {
        if (raw == null || raw.length() == 0) return null;
        String[] parts = raw.split("\\|", -1);
        if (parts.length != 3 || !String.valueOf(VERSION).equals(parts[0])
                || parts[1].length() == 0) return null;
        Map<String, Object> vals = new LinkedHashMap<String, Object>();
        if (parts[2].length() > 0) {
            for (String kv : parts[2].split(",", -1)) {
                int eq = kv.indexOf('=');
                if (eq <= 0) return null;
                String k = kv.substring(0, eq);
                double v;
                try {
                    v = Double.parseDouble(kv.substring(eq + 1));
                } catch (NumberFormatException e) {
                    return null;
                }
                if (Double.isNaN(v) || Double.isInfinite(v)) return null;
                vals.put(k, Double.valueOf(v));
            }
        }
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        out.put("key", parts[1]);
        out.put("profile", Profile.fromMap(vals));
        return out;
    }

    private static SharedPreferences sp() {
        return app == null ? null : app.getSharedPreferences(PREF, Context.MODE_PRIVATE);
    }

    public static void save(String key, Profile p) {
        SharedPreferences s = sp();
        if (s == null) return;
        String raw = encode(key, p);
        if (raw.length() == 0) return;
        s.edit().putString(KEY, raw).apply();
    }

    public static void clear() {
        SharedPreferences s = sp();
        if (s == null) return;
        s.edit().remove(KEY).apply();
    }

    /** 启动时恢复草稿；返回 true 表示已灌进 WeakNet.I 的 pending 槽位。 */
    public static boolean restore() {
        SharedPreferences s = sp();
        if (s == null) return false;
        Map<String, Object> got = decode(s.getString(KEY, ""));
        if (got == null) {
            clear();
            return false;
        }
        WeakNet.I.pendingKey = (String) got.get("key");
        WeakNet.I.pendingProfile = (Profile) got.get("profile");
        WeakNet.I.presetKey = WeakNet.I.pendingKey;
        WeakNet.I.log("config", "已恢复上次停止态草稿：" + WeakNet.I.pendingKey);
        return true;
    }
}
