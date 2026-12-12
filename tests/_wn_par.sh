#!/system/bin/sh
# 用法: wn_par.sh <host> <port> <bytes_each> <conns>
# 设备内并发下载：并行跑 N 个探针，输出总字节与总墙钟。
# 必须在设备内并行（而不是从 PC 并发 adb shell）——adb shell 是串行排队，
# 从 PC 侧并发会被 adb 自己串行化，测出来的根本不是并发。
#
# 关键修正（2026-10-25 第二轮）：旧版所有子探针共用同一个输出文件
# /data/local/tmp/wn_out，且每个子探针启动时都 rm -f 它。并发时一个探针的
# wc -c 会读到别的探针写进去的字节，提前退出轮询 → 测量窗口被压缩，
# 表现为「并发度越高、测得的总带宽越高」（4 并发 1.15x、8 并发 1.29x）。
# 这是测量缺陷不是产品缺陷。现在每个子探针带自己的 tag，写独立文件。
#
# 关键修正（2026-12-09）：两处会让带宽算出天文数字的口径缺陷，均与产品无关：
#   1) 本脚本调用 now()，但该函数只定义在 wn_tun.sh 内部、从未导出 →
#      父级墙钟 S/E 恒为空（设备上打印 now: inaccessible or not found）。
#      现在本脚本自带同实现。
#   2) wn_tun.sh 于 2026-11-29 重构后输出改为 **3 个**数字
#      （BYTES <实收字节> <耗时ms> <期望字节>），本脚本仍按旧 4 数字
#      ($2,$3,$4,$5) 解析，把「期望字节」当成结束时间戳：
#      窗口 = 期望字节 - 起始ms ≈ 1.05e6 ms（约 17 分钟），
#      4 并发 4194480 B 被算成 32 kbps（设定 2000，0.02x）——字节其实全收满。
#      现在按 3 数字格式解析，窗口统一用父级墙钟（真正的「首启→末完」跨度）。
H=$1; P=$2; B=$3; N=$4
now() { read U _ < /proc/uptime; echo "$U" | awk -F. '{printf "%d", $1*1000 + substr($2 "00", 1, 3)}'; }
rm -f /data/local/tmp/par_*.txt /data/local/tmp/wn_out_*.bin
S=$(now)
i=1
while [ $i -le $N ]; do
  sh /data/local/tmp/wn_tun.sh $H $P $B $i > /data/local/tmp/par_$i.txt 2>/dev/null &
  i=$((i+1))
done
wait
E=$(now)
TOT=0; BAD=0
i=1
while [ $i -le $N ]; do
  # wn_tun.sh 当前格式：BYTES <实收字节> <耗时ms> <期望字节>
  set -- $(awk '/^BYTES/{print $2, $4}' /data/local/tmp/par_$i.txt 2>/dev/null)
  V=${1:-0}; EX=${2:-0}
  TOT=$((TOT + V))
  [ "$V" -lt "$EX" ] && BAD=$((BAD+1))
  i=$((i+1))
done
# 窗口取父级墙钟：子探针只报自身耗时，反推不出重叠区间；
# 「第一条开始到最后一条结束」这一口径用 S/E 最接近，也不会把字节数量纲混进来。
WIN=$((E-S))
[ "$WIN" -le 0 ] && WIN=1
echo "PAR $TOT $WIN $N $BAD"
