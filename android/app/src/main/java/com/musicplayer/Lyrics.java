package com.musicplayer;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Parsed LRC lyrics: timed lines sorted by timestamp, or plain (unsynced) lines with time -1.
 * Pure Java (no Android imports) so the parser can be unit tested on the host.
 */
public final class Lyrics {
    public static final class Line {
        public final long timeMs;
        public final String text;

        public Line(long timeMs, String text) {
            this.timeMs = timeMs;
            this.text = text;
        }
    }

    public final List<Line> lines;
    public final boolean synced;

    private Lyrics(List<Line> lines, boolean synced) {
        this.lines = lines;
        this.synced = synced;
    }

    public boolean isEmpty() {
        return lines.isEmpty();
    }

    private static final Pattern TIME_TAG = Pattern.compile("\\[(\\d{1,3}):(\\d{1,2})(?:[.:](\\d{1,3}))?\\]");
    private static final Pattern OFFSET_TAG = Pattern.compile("^\\[offset:\\s*([+-]?\\d+)\\s*\\]$", Pattern.CASE_INSENSITIVE);

    public static Lyrics parse(String raw) {
        List<Line> timed = new ArrayList<>();
        List<Line> plain = new ArrayList<>();
        if (raw == null) {
            return new Lyrics(timed, false);
        }
        long offsetMs = 0;
        String normalized = raw.replace("\r\n", "\n").replace('\r', '\n');
        for (String rawLine : normalized.split("\n")) {
            String line = rawLine.trim();
            if (line.isEmpty()) {
                continue;
            }
            Matcher om = OFFSET_TAG.matcher(line);
            if (om.matches()) {
                try {
                    offsetMs = Long.parseLong(om.group(1));
                } catch (NumberFormatException ignored) {
                    offsetMs = 0;
                }
                continue;
            }
            List<Long> stamps = new ArrayList<>();
            int idx = 0;
            Matcher tm = TIME_TAG.matcher(line);
            while (tm.find() && tm.start() == idx) {
                stamps.add(toMillis(tm.group(1), tm.group(2), tm.group(3)));
                idx = tm.end();
            }
            if (!stamps.isEmpty()) {
                String text = line.substring(idx).trim();
                if (text.isEmpty()) {
                    continue; // instrumental gap marker
                }
                for (Long t : stamps) {
                    timed.add(new Line(t, text));
                }
            } else if (!isTagLine(line)) {
                plain.add(new Line(-1, line));
            }
        }
        if (!timed.isEmpty()) {
            if (offsetMs != 0) {
                List<Line> shifted = new ArrayList<>(timed.size());
                for (Line l : timed) {
                    shifted.add(new Line(Math.max(0, l.timeMs + offsetMs), l.text));
                }
                timed = shifted;
            }
            Collections.sort(timed, new Comparator<Line>() {
                @Override
                public int compare(Line a, Line b) {
                    return Long.compare(a.timeMs, b.timeMs);
                }
            });
            return new Lyrics(timed, true);
        }
        if (!plain.isEmpty()) {
            return new Lyrics(plain, false);
        }
        return new Lyrics(timed, false);
    }

    private static boolean isTagLine(String line) {
        // Metadata tags like [ti:...], [ar:...], [al:...], [by:...], [length:...].
        return line.startsWith("[") && line.endsWith("]") && line.indexOf(':') > 1;
    }

    private static long toMillis(String min, String sec, String frac) {
        long m = Long.parseLong(min);
        long s = Long.parseLong(sec);
        long ms = 0;
        if (frac != null && !frac.isEmpty()) {
            long v = Long.parseLong(frac);
            int digits = frac.length();
            if (digits == 1) {
                ms = v * 100;
            } else if (digits == 2) {
                ms = v * 10;
            } else {
                ms = v;
            }
        }
        return m * 60000L + s * 1000L + ms;
    }

    /** Index of the line active at posMs; returns -1 for unsynced lyrics or empty lyrics. */
    public int indexAt(long posMs) {
        if (!synced || lines.isEmpty()) {
            return -1;
        }
        int lo = 0;
        int hi = lines.size() - 1;
        int ans = 0;
        while (lo <= hi) {
            int mid = (lo + hi) >>> 1;
            if (lines.get(mid).timeMs <= posMs) {
                ans = mid;
                lo = mid + 1;
            } else {
                hi = mid - 1;
            }
        }
        return ans;
    }
}
