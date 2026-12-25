"""Shared data models (tracks, folders, playlists, import plans)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Track:
    path: str
    title: str
    artist: str = "未知歌手"
    song_title: str = ""
    duration_ms: int = 0

    def __post_init__(self) -> None:
        if not self.artist:
            self.artist = "未知歌手"


@dataclass
class FolderInfo:
    path: str
    name: str
    count: int = 0
    sub_count: int = 0
    depth: int = 0


@dataclass
class PlaylistInfo:
    id: str
    name: str
    count: int = 0
    favorite: bool = False
    recent: bool = False


@dataclass
class ImportSource:
    src_path: str
    name: str
    display_title: str = ""
    song_title: str = ""
    artist: str = ""
    format: str = ""
    size: int = 0
    duration_ms: int = 0


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class LinkItem:
    bvid: str = ""
    aid: int = 0
    title: str = ""
    pic: str = ""
    cid: int = 0
    page: int = 1
    part: str = ""
    duration_ms: int = 0
    raw_name: str = ""      # full display title (list name)
    song_title: str = ""    # parsed song name (metadata)
    artist: str = ""        # parsed artist / composer
    link_no: int = 0
    link_count: int = 0
    page_no: int = 0
    page_count: int = 0


@dataclass
class LinkPlan:
    items: list[LinkItem] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    failed: int = 0


@dataclass
class LinkResult:
    imported: int = 0
    failed: int = 0
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
