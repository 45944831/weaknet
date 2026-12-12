package com.weaknet.app;

/** 持续时长只使用单调时间；墙钟只用于日志与报告。 */
final class MonoClock {
    private MonoClock() { }
    static long millis() { return System.nanoTime() / 1000000L; }
}
