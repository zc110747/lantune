package com.musicplayer;

import java.io.File;

/** One local audio track stored in the app private music folder. */
public class Track {
    public String title;      // list / music name (full video title for link imports)
    public String songTitle;  // parsed song name stored as audio metadata
    public String artist;
    public String path;
    public long durationMs;

    public Track(String title, String artist, String path, long durationMs) {
        this(title, "", artist, path, durationMs);
    }

    public Track(String title, String songTitle, String artist, String path, long durationMs) {
        this.title = title;
        this.songTitle = songTitle == null ? "" : songTitle;
        this.artist = artist;
        this.path = path;
        this.durationMs = durationMs;
    }

    public File file() {
        return new File(path);
    }
}
