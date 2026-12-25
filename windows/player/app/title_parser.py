"""Extract song name and performer/composer from a video title (port of Android TitleParser).

Examples: "[精彩音乐汇]歌曲《把未来点亮》 演唱：李昕融" -> 把未来点亮 / 李昕融.
Missing fields stay empty instead of being guessed from unrelated text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Meta:
    title: str
    artist: str


ROLE_RE = re.compile(
    r"(演唱|歌手|原唱|翻唱|作曲|作词|编曲|Cover|COVER|cover|Artist|Vocal)"
    r"\s*[:：]\s*([^\s,，。;；|【】\[\]()（）]+)"
)
ANGLE_RE = re.compile(r"《([^《》]{1,60})》")
BRACKET_NAME_RE = re.compile(r"【([^【】]{1,60})】")
LEADING_TAG_RE = re.compile(r"^\s*(?:【[^】]*】|\[[^\]]*\]|（[^）]*）|\([^)]*\))\s*")
ROLE_CUT_RE = re.compile(
    r"(?:主演|演唱|翻唱|歌曲|电视剧|电影|主题曲|片头曲|片尾曲|插曲|经典|儿歌|MV|官方|高清|现场|"
    r"完整版|纯享版|Live|LIVE|4K|修复|动画|合集)"
)
TAG_WORDS_RE = re.compile(
    r"(?i)(?:4k|8k|1080p|720p|hd|hi-?res|hifi|高音质|超清|高清|修复|完整版|现场|纯享|官方|mv|"
    r"live|歌词|动态|合集|歌曲|经典|儿歌|动画|电视剧|电影|主题曲|片头曲|片尾曲|插曲|原唱|翻唱|"
    r"演唱|伴奏|纯音乐|音质|无损|母带|发烧|试听)"
)
NOISE_SUFFIX_RE = re.compile(
    r"(?i)\s*(?:官方)?\s*(?:MV|M/V|Live|现场版?|完整版|纯享版?|高清|4K|1080P|720P|HD|动态歌词|歌词版?)\s*$"
)
SEP_RE = re.compile(
    r"\s+(?:-|–|—|－)\s+|\s*(?:–|—|－)\s*|(?<=[\u4e00-\u9fa5])\s*-\s*(?=[\u4e00-\u9fa5])"
)
TRIM_PUNCT_RE = re.compile(r"^[\s,，、/|:：·\-]+|[\s,，、/|:：·\-]+$")
BRACKET_GROUP_RE = re.compile(r"【([^【】]*)】|\[([^\[\]]*)\]")

COMPOUND_SURNAMES = (
    "欧阳", "太史", "端木", "上官", "司马", "东方", "独孤", "南宫", "万俟", "闻人",
    "夏侯", "诸葛", "尉迟", "公羊", "赫连", "澹台", "皇甫", "宗政", "濮阳", "公冶",
    "太叔", "申屠", "公孙", "慕容", "仲孙", "钟离", "长孙", "宇文", "司徒", "鲜于",
    "司空", "闾丘", "子车", "亓官", "司寇", "巫马", "公西", "颛孙", "壤驷", "公良",
    "漆雕", "乐正", "宰父", "谷梁", "拓跋", "夹谷", "轩辕", "令狐", "段干", "百里",
    "呼延", "东郭", "南门", "羊舌", "微生", "公户", "公玉", "公仪", "梁丘", "公仲",
    "公上", "公门", "公山", "公坚", "左丘", "公伯", "西门", "公祖", "第五", "公乘",
    "贯丘", "公皙", "南荣", "东里", "东宫", "仲长", "子书", "子桑", "即墨", "达奚",
    "褚师",
)
SINGLE_SURNAMES = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章"
    "云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常"
    "乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞"
    "熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
    "虞万支柯昝管卢莫经房裘缪干解应宗丁宣邓郁单杭洪包诸左石崔吉钮龚程嵇邢滑裴陆荣翁荀"
    "羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁"
    "仇栾暴甘钭厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池"
    "乔阴郁胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍却璩桑桂濮牛寿通边扈燕冀郏浦尚农温"
    "别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧"
    "殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游"
    "竺权逯盖益桓公朴肖付闫覃麦冼揭区容蓝韦农蒙莫岑黎易常武乔贺赖龚文龙万段雷钱汤尹"
)


def normalize(raw: str | None) -> str:
    if raw is None:
        return ""
    s = raw.replace("\u3000", " ")
    return re.sub(r"\s+", " ", s).strip()


def parse(raw: str | None) -> Meta:
    s = normalize(raw)
    if not s:
        return Meta("", "")
    roles: dict[str, str] = {}
    for m in ROLE_RE.finditer(s):
        k = _normalize_role(m.group(1))
        v = _clean_artist(m.group(2))
        if v and k not in roles:
            roles[k] = v
    artist = _first_role(roles, "演唱", "歌手", "原唱", "翻唱", "cover", "artist", "vocal", "作曲", "作词", "编曲")
    name = ""
    angles = []
    for am in ANGLE_RE.finditer(s):
        v = _clean_name(am.group(1))
        if v:
            angles.append(v)
    if angles:
        # Last 《...》 is usually the song when the title also names a drama/film.
        name = angles[-1]
        if not artist:
            idx = s.find("《")
            artist = _artist_from_prefix(s[:idx]) if idx >= 0 else ""
    else:
        bracket_name = ""
        bracket_start = -1
        for bm in BRACKET_NAME_RE.finditer(s):
            content = bm.group(1).strip()
            if not _is_tag_like(content):
                bracket_name = _clean_name(content)
                bracket_start = bm.start()
                break
        if bracket_name:
            name = bracket_name
            if not artist and bracket_start > 0:
                artist = _artist_from_prefix(s[:bracket_start])
        if not name:
            parts = _split_artist_name(s)
            if parts is not None:
                if not artist:
                    artist = _clean_artist(parts[0])
                name = _clean_name(parts[1])
        if not name:
            name = _clean_name(_strip_leading_tags(s))
    if not name:
        name = _clean_name(s)
    if not name:
        name = s
    if len(name) > 60:
        name = name[:60].strip()
    if artist and (artist.lower() == name.lower() or len(artist) > 40):
        artist = ""
    return Meta(name, artist)


def _first_role(roles: dict[str, str], *keys: str) -> str:
    for k in keys:
        v = roles.get(k)
        if v:
            return v
    return ""


def _normalize_role(role: str) -> str:
    r = role.strip()
    low = r.lower()
    if low == "cover":
        return "cover"
    if low == "artist":
        return "artist"
    if low == "vocal":
        return "vocal"
    return r


def _artist_from_prefix(prefix: str) -> str:
    """Prefix before 《 or 【 often starts with the performer, e.g. "腾格尔", "[4K]周杰伦"."""
    p = normalize(prefix)
    if not p:
        return ""
    brackets: list[str] = []
    while True:
        m = LEADING_TAG_RE.match(p)
        if not m:
            break
        g = m.group(0).strip()
        if len(g) >= 2:
            brackets.append(g[1:-1].strip())
        p = p[m.end():]
    cm = ROLE_CUT_RE.search(p)
    if cm:
        p = p[:cm.start()]
    p = _clean_artist(p)
    if p:
        # "在百万豪装录音棚大声听 李荣浩" -> use the last segment as the name.
        segs = p.split()
        if len(segs) > 1:
            last = _clean_artist(segs[-1])
            if last and not _is_tag_like(last):
                p = last
        return p
    for c in reversed(brackets):
        cc = _clean_artist(c)
        if cc and not _is_tag_like(cc):
            return cc
    return ""


def _split_artist_name(s: str):
    """'歌手 - 歌名' / '歌手-歌名' split; returns None when there is no usable separator."""
    m = SEP_RE.search(s)
    if not m:
        return None
    left = s[:m.start()].strip()
    right = s[m.end():].strip()
    if not left or not right:
        return None
    if len(left) > 40 or len(right) > 60:
        return None
    l = _clean_artist(left)
    r = _clean_artist(right)
    spaced = m.start() > 0 and s[m.start()].isspace()
    if spaced:
        # "artist - song" (spaces around the dash) is the standard music filename convention.
        return left, right
    l_artist = _looks_like_artist(left)
    r_artist = _looks_like_artist(right)
    if r_artist and not l_artist:
        return right, left
    if l_artist and not r_artist:
        return left, right
    if _has_cjk(left) and _has_cjk(right) and len(l) != len(r):
        # Unspaced CJK dash with ambiguous sides: the longer side is usually the performer.
        return (left, right) if len(l) > len(r) else (right, left)
    return left, right


def _looks_like_artist(s: str) -> bool:
    v = _clean_artist(s)
    if not v or len(v) > 8:
        return False
    for c in COMPOUND_SURNAMES:
        if v.startswith(c):
            return True
    return len(v) <= 4 and v[0] in SINGLE_SURNAMES


def _has_cjk(s: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fa5" for ch in s)


def _strip_leading_tags(s: str) -> str:
    p = s
    while True:
        m = LEADING_TAG_RE.match(p)
        if not m:
            break
        p = p[m.end():]
    return p


def _clean_name(s: str) -> str:
    v = _strip_tag_brackets(s)
    for _ in range(3):
        nxt = NOISE_SUFFIX_RE.sub("", v).strip()
        if nxt == v:
            break
        v = nxt
    v = TRIM_PUNCT_RE.sub("", v).strip()
    return normalize(v)


def _clean_artist(s: str) -> str:
    v = _strip_leading_tags(normalize(s))
    v = _strip_tag_brackets(v)
    v = TRIM_PUNCT_RE.sub("", v).strip()
    if not v or re.fullmatch(r"[0-9\s.]+", v):
        return ""
    return v


def _strip_tag_brackets(s: str) -> str:
    """Remove bracket groups that only contain quality/tag words, e.g. 【Hi-Res无损音质】."""
    v = normalize(s)

    def repl(m: re.Match) -> str:
        content = m.group(1) if m.group(1) is not None else (m.group(2) or "")
        return "" if _is_tag_like(content) else m.group(0)

    v = BRACKET_GROUP_RE.sub(repl, v)
    return normalize(v)


def _is_tag_like(content: str) -> bool:
    t = content.lower()
    t = TAG_WORDS_RE.sub("", t)
    t = re.sub(r"[\s\d\[\]【】()（）\-_/|·.,，、!！?？~～+＋]", "", t)
    return t == ""
