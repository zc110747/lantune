jump3r-1.0.5-min.jar
====================
Source : https://central.sonatype.com/artifact/de.sciss/jump3r/1.0.5
         (de.sciss:jump3r:1.0.5, "Java Unofficial MP3 EncodeR - a Java port of LAME")
License: LGPL v2.1 or later
Pruned : contains only de/sciss/jump3r/mp3/** and de/sciss/jump3r/mpg/** classes.
         lowlevel/LameEncoder, lowlevel/LameDecoder and Main were removed because
         they depend on javax.sound.sampled, which is not available on Android.
Usage  : WAV -> MP3 encoding in com.musicplayer.Mp3Encoder (320 kbps CBR, quality 5).
