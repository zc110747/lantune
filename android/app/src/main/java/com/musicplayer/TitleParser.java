package com.musicplayer;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Extracts song name and performer/composer from a video title.
 * Examples: "[精彩音乐汇]歌曲《把未来点亮》 演唱：李昕融" -> 把未来点亮 / 李昕融.
 * Missing fields stay empty instead of being guessed from unrelated text.
 */
public final class TitleParser {
    public static final class Meta {
        public final String title;
        public final String artist;

        public Meta(String title, String artist) {
            this.title = title;
            this.artist = artist;
        }
    }

    private static final Pattern ROLE_RE = Pattern.compile(
            "(演唱|歌手|原唱|翻唱|作曲|作词|编曲|Cover|COVER|cover|Artist|Vocal)"
                    + "\\s*[:：]\\s*([^\\s,，。;；|【】\\[\\]()（）]+)");
    private static final Pattern ANGLE_RE = Pattern.compile("《([^《》]{1,60})》");
    private static final Pattern BRACKET_NAME_RE = Pattern.compile("【([^【】]{1,60})】");
    private static final Pattern LEADING_TAG_RE = Pattern.compile(
            "^\\s*(?:【[^】]*】|\\[[^\\]]*\\]|（[^）]*）|\\([^)]*\\))\\s*");
    private static final Pattern ROLE_CUT_RE = Pattern.compile(
            "(?:主演|演唱|翻唱|歌曲|电视剧|电影|主题曲|片头曲|片尾曲|插曲|经典|儿歌|MV|官方|高清|现场|完整版|纯享版|Live|LIVE|4K|修复|动画|合集)");
    private static final Pattern TAG_WORDS_RE = Pattern.compile(
            "(?i)(?:4k|8k|1080p|720p|hd|hi-?res|hifi|高音质|超清|高清|修复|完整版|现场|纯享|官方|mv|live|歌词|动态|合集|歌曲|经典|儿歌|动画|电视剧|电影|主题曲|片头曲|片尾曲|插曲|原唱|翻唱|演唱|伴奏|纯音乐|音质|无损|母带|发烧|试听)");
    private static final Pattern NOISE_SUFFIX_RE = Pattern.compile(
            "(?i)\\s*(?:官方)?\\s*(?:MV|M/V|Live|现场版?|完整版|纯享版?|高清|4K|1080P|720P|HD|动态歌词|歌词版?)\\s*$");
    private static final Pattern SEP_RE = Pattern.compile(
            "\\s+(?:-|–|—|－)\\s+|\\s*(?:–|—|－)\\s*|(?<=[\\u4e00-\\u9fa5])\\s*-\\s*(?=[\\u4e00-\\u9fa5])");
    private static final Pattern TRIM_PUNCT_RE = Pattern.compile(
            "^[\\s,，、/|:：·\\-]+|[\\s,，、/|:：·\\-]+$");
    private static final Pattern BRACKET_GROUP_RE = Pattern.compile("【([^【】]*)】|\\[([^\\[\\]]*)\\]");
    private static final String[] COMPOUND_SURNAMES = {
            "欧阳", "太史", "端木", "上官", "司马", "东方", "独孤", "南宫", "万俟", "闻人",
            "夏侯", "诸葛", "尉迟", "公羊", "赫连", "澹台", "皇甫", "宗政", "濮阳", "公冶",
            "太叔", "申屠", "公孙", "慕容", "仲孙", "钟离", "长孙", "宇文", "司徒", "鲜于",
            "司空", "闾丘", "子车", "亓官", "司寇", "巫马", "公西", "颛孙", "壤驷", "公良",
            "漆雕", "乐正", "宰父", "谷梁", "拓跋", "夹谷", "轩辕", "令狐", "段干", "百里",
            "呼延", "东郭", "南门", "羊舌", "微生", "公户", "公玉", "公仪", "梁丘", "公仲",
            "公上", "公门", "公山", "公坚", "左丘", "公伯", "西门", "公祖", "第五", "公乘",
            "贯丘", "公皙", "南荣", "东里", "东宫", "仲长", "子书", "子桑", "即墨", "达奚",
            "褚师"
    };
    private static final String SINGLE_SURNAMES =
            "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章"
            + "云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常"
            + "乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞"
            + "熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
            + "虞万支柯昝管卢莫经房裘缪干解应宗丁宣邓郁单杭洪包诸左石崔吉钮龚程嵇邢滑裴陆荣翁荀"
            + "羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁"
            + "仇栾暴甘钭厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池"
            + "乔阴郁胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍却璩桑桂濮牛寿通边扈燕冀郏浦尚农温"
            + "别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧"
            + "殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游"
            + "竺权逯盖益桓公朴肖付闫覃麦冼揭区容蓝韦农蒙莫岑黎易常武乔贺赖龚文龙万段雷钱汤尹";

    private TitleParser() {
    }

    public static Meta parse(String raw) {
        String s = normalize(raw);
        if (s.isEmpty()) {
            return new Meta("", "");
        }
        Map<String, String> roles = new LinkedHashMap<>();
        Matcher rm = ROLE_RE.matcher(s);
        while (rm.find()) {
            String k = normalizeRole(rm.group(1));
            String v = cleanArtist(rm.group(2));
            if (!v.isEmpty() && !roles.containsKey(k)) {
                roles.put(k, v);
            }
        }
        String artist = firstRole(roles, "演唱", "歌手", "原唱", "翻唱", "cover", "artist", "vocal", "作曲", "作词", "编曲");
        String name = "";

        List<String> angles = new ArrayList<>();
        Matcher am = ANGLE_RE.matcher(s);
        while (am.find()) {
            String v = cleanName(am.group(1));
            if (!v.isEmpty()) {
                angles.add(v);
            }
        }
        if (!angles.isEmpty()) {
            // Last 《...》 is usually the song when the title also names a drama/film.
            name = angles.get(angles.size() - 1);
            if (artist.isEmpty()) {
                int idx = s.indexOf('《');
                artist = artistFromPrefix(s.substring(0, idx));
            }
        } else {
            int bracketStart = -1;
            String bracketName = "";
            Matcher bm = BRACKET_NAME_RE.matcher(s);
            while (bm.find()) {
                String content = bm.group(1).trim();
                if (!isTagLike(content)) {
                    bracketName = cleanName(content);
                    bracketStart = bm.start();
                    break;
                }
            }
            if (!bracketName.isEmpty()) {
                name = bracketName;
                if (artist.isEmpty() && bracketStart > 0) {
                    artist = artistFromPrefix(s.substring(0, bracketStart));
                }
            }
            if (name.isEmpty()) {
                String[] parts = splitArtistName(s);
                if (parts != null) {
                    if (artist.isEmpty()) {
                        artist = cleanArtist(parts[0]);
                    }
                    name = cleanName(parts[1]);
                }
            }
            if (name.isEmpty()) {
                name = cleanName(stripLeadingTags(s));
            }
        }
        if (name.isEmpty()) {
            name = cleanName(s);
        }
        if (name.isEmpty()) {
            name = s;
        }
        if (name.length() > 60) {
            name = name.substring(0, 60).trim();
        }
        if (!artist.isEmpty() && (artist.equalsIgnoreCase(name) || artist.length() > 40)) {
            artist = "";
        }
        return new Meta(name, artist);
    }

    private static String firstRole(Map<String, String> roles, String... keys) {
        for (String k : keys) {
            String v = roles.get(k);
            if (v != null && !v.isEmpty()) {
                return v;
            }
        }
        return "";
    }

    private static String normalizeRole(String role) {
        String r = role.trim();
        if ("Cover".equalsIgnoreCase(r) || "COVER".equalsIgnoreCase(r) || "cover".equalsIgnoreCase(r)) {
            return "cover";
        }
        if ("Artist".equalsIgnoreCase(r)) {
            return "artist";
        }
        if ("Vocal".equalsIgnoreCase(r)) {
            return "vocal";
        }
        return r;
    }

    /** Prefix before 《 or 【 often starts with the performer, e.g. "腾格尔", "[4K]周杰伦". */
    private static String artistFromPrefix(String prefix) {
        String p = normalize(prefix);
        if (p.isEmpty()) {
            return "";
        }
        List<String> brackets = new ArrayList<>();
        while (true) {
            Matcher m = LEADING_TAG_RE.matcher(p);
            if (!m.find()) {
                break;
            }
            String g = m.group().trim();
            if (g.length() >= 2) {
                brackets.add(g.substring(1, g.length() - 1).trim());
            }
            p = p.substring(m.end());
        }
        Matcher cm = ROLE_CUT_RE.matcher(p);
        if (cm.find()) {
            p = p.substring(0, cm.start());
        }
        p = cleanArtist(p);
        if (!p.isEmpty()) {
            // "在百万豪装录音棚大声听 李荣浩" -> use the last segment as the name.
            String[] segs = p.split("\\s+");
            if (segs.length > 1) {
                String last = cleanArtist(segs[segs.length - 1]);
                if (!last.isEmpty() && !isTagLike(last)) {
                    p = last;
                }
            }
            return p;
        }
        for (int i = brackets.size() - 1; i >= 0; i--) {
            String c = cleanArtist(brackets.get(i));
            if (!c.isEmpty() && !isTagLike(c)) {
                return c;
            }
        }
        return "";
    }

    /** "歌手 - 歌名" / "歌手-歌名" split; returns null when there is no usable separator. */
    private static String[] splitArtistName(String s) {
        Matcher m = SEP_RE.matcher(s);
        if (!m.find()) {
            return null;
        }
        String left = s.substring(0, m.start()).trim();
        String right = s.substring(m.end()).trim();
        if (left.isEmpty() || right.isEmpty()) {
            return null;
        }
        if (left.length() > 40 || right.length() > 60) {
            return null;
        }
        String l = cleanArtist(left);
        String r = cleanArtist(right);
        boolean spaced = m.start() > 0 && Character.isWhitespace(s.charAt(m.start()));
        if (spaced) {
            // "artist - song" (spaces around the dash) is the standard music filename convention.
            return new String[]{left, right};
        }
        boolean lArtist = looksLikeArtist(left);
        boolean rArtist = looksLikeArtist(right);
        if (rArtist && !lArtist) {
            return new String[]{right, left};
        }
        if (lArtist && !rArtist) {
            return new String[]{left, right};
        }
        if (hasCjk(left) && hasCjk(right) && l.length() != r.length()) {
            // Unspaced CJK dash with ambiguous sides: the longer side is usually the performer.
            return l.length() > r.length() ? new String[]{left, right} : new String[]{right, left};
        }
        return new String[]{left, right};
    }

    private static boolean looksLikeArtist(String s) {
        String v = cleanArtist(s);
        if (v.isEmpty() || v.length() > 8) {
            return false;
        }
        for (String c : COMPOUND_SURNAMES) {
            if (v.startsWith(c)) {
                return true;
            }
        }
        return v.length() <= 4 && SINGLE_SURNAMES.indexOf(v.charAt(0)) >= 0;
    }

    private static boolean hasCjk(String s) {
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c >= '\u4e00' && c <= '\u9fa5') {
                return true;
            }
        }
        return false;
    }

    private static String stripLeadingTags(String s) {
        String p = s;
        while (true) {
            Matcher m = LEADING_TAG_RE.matcher(p);
            if (!m.find()) {
                break;
            }
            p = p.substring(m.end());
        }
        return p;
    }

    private static String cleanName(String s) {
        String v = stripTagBrackets(s);
        for (int i = 0; i < 3; i++) {
            String next = NOISE_SUFFIX_RE.matcher(v).replaceAll("").trim();
            if (next.equals(v)) {
                break;
            }
            v = next;
        }
        v = TRIM_PUNCT_RE.matcher(v).replaceAll("").trim();
        return normalize(v);
    }

    private static String cleanArtist(String s) {
        String v = stripLeadingTags(normalize(s));
        v = stripTagBrackets(v);
        v = TRIM_PUNCT_RE.matcher(v).replaceAll("").trim();
        if (v.isEmpty() || v.matches("[0-9\\s.]+")) {
            return "";
        }
        return v;
    }

    /** Remove bracket groups that only contain quality/tag words, e.g. 【Hi-Res无损音质】. */
    private static String stripTagBrackets(String s) {
        String v = normalize(s);
        Matcher bm = BRACKET_GROUP_RE.matcher(v);
        StringBuffer sb = new StringBuffer();
        while (bm.find()) {
            String content = bm.group(1) != null ? bm.group(1) : bm.group(2);
            String rep = isTagLike(content) ? "" : bm.group();
            bm.appendReplacement(sb, Matcher.quoteReplacement(rep));
        }
        bm.appendTail(sb);
        return normalize(sb.toString());
    }

    private static boolean isTagLike(String content) {
        String t = content.toLowerCase(Locale.ROOT);
        t = TAG_WORDS_RE.matcher(t).replaceAll("");
        t = t.replaceAll("[\\s\\d\\[\\]【】()（）\\-_/|·.,，、!！?？~～+＋]", "");
        return t.isEmpty();
    }

    private static String normalize(String s) {
        if (s == null) {
            return "";
        }
        return s.replace('\u3000', ' ').replaceAll("\\s+", " ").trim();
    }
}
