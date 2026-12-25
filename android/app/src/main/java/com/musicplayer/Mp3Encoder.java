package com.musicplayer;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.RandomAccessFile;

import de.sciss.jump3r.mp3.BRHist;
import de.sciss.jump3r.mp3.BitStream;
import de.sciss.jump3r.mp3.GainAnalysis;
import de.sciss.jump3r.mp3.GetAudio;
import de.sciss.jump3r.mp3.ID3Tag;
import de.sciss.jump3r.mp3.Lame;
import de.sciss.jump3r.mp3.LameGlobalFlags;
import de.sciss.jump3r.mp3.Parse;
import de.sciss.jump3r.mp3.Presets;
import de.sciss.jump3r.mp3.Quantize;
import de.sciss.jump3r.mp3.QuantizePVT;
import de.sciss.jump3r.mp3.Reservoir;
import de.sciss.jump3r.mp3.Takehiro;
import de.sciss.jump3r.mp3.Util;
import de.sciss.jump3r.mp3.VBRTag;
import de.sciss.jump3r.mp3.Version;
import de.sciss.jump3r.mpg.Common;
import de.sciss.jump3r.mpg.Interface;
import de.sciss.jump3r.mpg.MPGLib;

/**
 * WAV (PCM 16-bit) -> MP3 encoder backed by the pure-Java LAME port jump3r.
 * No native library or javax.sound dependency, so it runs on Android.
 */
public final class Mp3Encoder {
    public interface Progress {
        void onProgress(int percent);
    }

    private static final int CHUNK_BYTES = 1152 * 2 * 2 * 4; // 4 MPEG1 frames, stereo 16-bit

    private final int channels;
    private final int sampleRate;
    private final Lame lame = new Lame();
    private final GetAudio gaud = new GetAudio();
    private final GainAnalysis ga = new GainAnalysis();
    private final BitStream bs = new BitStream();
    private final Presets presets = new Presets();
    private final QuantizePVT qupvt = new QuantizePVT();
    private final Quantize qu = new Quantize();
    private final VBRTag vbr = new VBRTag();
    private final Version ver = new Version();
    private final ID3Tag id3 = new ID3Tag();
    private final Reservoir rv = new Reservoir();
    private final Takehiro tak = new Takehiro();
    private final Parse parse = new Parse();
    private final BRHist hist = new BRHist();
    private final MPGLib mpg = new MPGLib();
    private final Interface intf = new Interface();
    private final Common common = new Common();
    private final Util util = new Util();
    private final LameGlobalFlags gfp;

    private Mp3Encoder(int channels, int sampleRate, int bitrateKbps, int quality) throws IOException {
        this.channels = channels;
        this.sampleRate = sampleRate;
        lame.setModules(ga, bs, presets, qupvt, qu, vbr, ver, id3, mpg);
        bs.setModules(ga, mpg, ver, vbr);
        id3.setModules(bs, ver);
        presets.setModules(lame);
        qu.setModules(bs, rv, qupvt, tak);
        qupvt.setModules(tak, rv, lame.enc.psy);
        rv.setModules(bs);
        tak.setModules(qupvt);
        vbr.setModules(lame, bs, ver);
        gaud.setModules(parse, mpg);
        parse.setModules(ver, id3, presets);
        mpg.setModules(intf, common);
        intf.setModules(vbr, common);

        gfp = lame.lame_init();
        gfp.num_channels = channels;
        gfp.in_samplerate = sampleRate;
        gfp.brate = bitrateKbps;
        gfp.quality = quality;
        gfp.bWriteVbrTag = false;
        gfp.write_id3tag_automatic = false;
        id3.id3tag_init(gfp);
        int rc = lame.lame_init_params(gfp);
        if (rc < 0) {
            throw new IOException("MP3 编码器初始化失败（" + rc + "）");
        }
    }

    /** Encode a 16-bit PCM WAV file into an MP3 (with ID3v2 title/artist when present). */
    public static void encodeWavToMp3(File wav, File mp3, int bitrateKbps, String title, String artist,
                                      Progress progress) throws IOException {
        WavInfo info = readWavInfo(wav);
        if (info.channels < 1 || info.channels > 2) {
            throw new IOException("不支持的声道数：" + info.channels);
        }
        Mp3Encoder enc = new Mp3Encoder(info.channels, info.sampleRate, bitrateKbps, 5);
        boolean ok = false;
        try (RandomAccessFile raf = new RandomAccessFile(wav, "r");
             FileOutputStream fos = new FileOutputStream(mp3)) {
            raf.seek(info.dataOffset);
            byte[] id3 = buildId3(title, artist);
            if (id3.length > 0) {
                fos.write(id3);
            }
            int frameBytes = info.channels * 2;
            byte[] pcm = new byte[CHUNK_BYTES];
            byte[] out = new byte[65536];
            long remaining = info.dataSize;
            long done = 0;
            int lastPct = -1;
            while (remaining > 0) {
                int want = (int) Math.min(pcm.length, remaining);
                int read = readFully(raf, pcm, want);
                if (read <= 0) {
                    break;
                }
                int usable = read - (read % frameBytes);
                if (usable <= 0) {
                    break;
                }
                int n = enc.encodeChunk(pcm, usable, out);
                if (n < 0) {
                    throw new IOException("MP3 编码失败（" + n + "）");
                }
                if (n > 0) {
                    fos.write(out, 0, n);
                }
                remaining -= read;
                done += read;
                if (progress != null && info.dataSize > 0) {
                    int pct = (int) Math.min(100, done * 100 / info.dataSize);
                    if (pct != lastPct) {
                        lastPct = pct;
                        progress.onProgress(pct);
                    }
                }
            }
            int flushed = enc.lame.lame_encode_flush(enc.gfp, out, 0, out.length);
            if (flushed < 0) {
                throw new IOException("MP3 编码收尾失败（" + flushed + "）");
            }
            if (flushed > 0) {
                fos.write(out, 0, flushed);
            }
            fos.flush();
            ok = true;
        } finally {
            enc.lame.lame_close(enc.gfp);
            if (!ok) {
                //noinspection ResultOfMethodCallIgnored
                mp3.delete();
            }
        }
    }

    private int encodeChunk(byte[] pcm, int length, byte[] out) {
        int samples = length / 2;
        int[] sampleBuffer = new int[samples];
        int idx = samples;
        for (int i = samples * 2; (i -= 2) >= 0; ) {
            // 16-bit little-endian PCM -> signed int in the high 16 bits
            sampleBuffer[--idx] = ((pcm[i] & 0xff) << 16) | ((pcm[i + 1] & 0xff) << 24);
        }
        int frames = samples / channels;
        int[][] buffer = new int[2][frames];
        int p = samples;
        if (channels == 2) {
            for (int i = frames; --i >= 0; ) {
                buffer[1][i] = sampleBuffer[--p];
                buffer[0][i] = sampleBuffer[--p];
            }
        } else {
            for (int i = frames; --i >= 0; ) {
                int v = sampleBuffer[--p];
                buffer[0][i] = v;
                buffer[1][i] = v;
            }
        }
        return lame.lame_encode_buffer_int(gfp, buffer[0], buffer[1], frames, out, 0, out.length);
    }

    private static int readFully(RandomAccessFile raf, byte[] buf, int len) throws IOException {
        int total = 0;
        while (total < len) {
            int n = raf.read(buf, total, len - total);
            if (n < 0) {
                break;
            }
            total += n;
        }
        return total;
    }

    private static final class WavInfo {
        int channels;
        int sampleRate;
        int bits;
        long dataOffset;
        long dataSize;
    }

    private static WavInfo readWavInfo(File wav) throws IOException {
        WavInfo info = new WavInfo();
        boolean hasFmt = false;
        try (RandomAccessFile raf = new RandomAccessFile(wav, "r")) {
            byte[] hdr = new byte[12];
            raf.readFully(hdr);
            if (hdr[0] != 'R' || hdr[1] != 'I' || hdr[2] != 'F' || hdr[3] != 'F'
                    || hdr[8] != 'W' || hdr[9] != 'A' || hdr[10] != 'V' || hdr[11] != 'E') {
                throw new IOException("不是有效的 WAV 文件");
            }
            long len = raf.length();
            long pos = 12;
            byte[] ch = new byte[8];
            while (pos + 8 <= len) {
                raf.seek(pos);
                raf.readFully(ch);
                String id = new String(ch, 0, 4, "US-ASCII");
                long size = (ch[4] & 0xFFL) | ((ch[5] & 0xFFL) << 8) | ((ch[6] & 0xFFL) << 16) | ((ch[7] & 0xFFL) << 24);
                if ("fmt ".equals(id)) {
                    int fmtLen = (int) Math.min(size, 32);
                    byte[] fmt = new byte[fmtLen];
                    raf.readFully(fmt);
                    int format = le16(fmt, 0);
                    if (format != 1) {
                        throw new IOException("仅支持 PCM WAV");
                    }
                    info.channels = le16(fmt, 2);
                    info.sampleRate = le32(fmt, 4);
                    info.bits = le16(fmt, 14);
                    if (info.bits != 16) {
                        throw new IOException("仅支持 16-bit PCM");
                    }
                    hasFmt = true;
                } else if ("data".equals(id)) {
                    info.dataOffset = pos + 8;
                    info.dataSize = Math.min(size, len - info.dataOffset);
                    if (hasFmt && info.dataSize > 0) {
                        return info;
                    }
                }
                pos += 8 + size + (size & 1);
            }
        }
        if (!hasFmt || info.dataSize <= 0) {
            throw new IOException("WAV 文件缺少音频数据");
        }
        return info;
    }

    private static int le16(byte[] b, int off) {
        return (b[off] & 0xff) | ((b[off + 1] & 0xff) << 8);
    }

    private static int le32(byte[] b, int off) {
        return (b[off] & 0xff) | ((b[off + 1] & 0xff) << 8)
                | ((b[off + 2] & 0xff) << 16) | ((b[off + 3] & 0xff) << 24);
    }

    // ------------------------------------------------------------- ID3v2.3

    private static byte[] buildId3(String title, String artist) throws IOException {
        ByteArrayOutputStream frames = new ByteArrayOutputStream();
        addTextFrame(frames, "TIT2", title);
        addTextFrame(frames, "TPE1", artist);
        if (frames.size() == 0) {
            return new byte[0];
        }
        byte[] body = frames.toByteArray();
        int size = body.length;
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        out.write(new byte[]{'I', 'D', '3', 3, 0, 0});
        out.write((size >> 21) & 0x7f);
        out.write((size >> 14) & 0x7f);
        out.write((size >> 7) & 0x7f);
        out.write(size & 0x7f);
        out.write(body);
        return out.toByteArray();
    }

    private static void addTextFrame(ByteArrayOutputStream out, String id, String value) throws IOException {
        if (value == null || value.trim().isEmpty()) {
            return;
        }
        byte[] text = value.trim().getBytes("UTF-16LE");
        int size = 1 + 2 + text.length; // encoding byte + BOM + text
        out.write(id.getBytes("US-ASCII"));
        out.write((size >> 24) & 0xff);
        out.write((size >> 16) & 0xff);
        out.write((size >> 8) & 0xff);
        out.write(size & 0xff);
        out.write(0); // flags
        out.write(0);
        out.write(1); // UTF-16 with BOM
        out.write(0xFF);
        out.write(0xFE);
        out.write(text);
    }
}
