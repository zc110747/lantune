package com.musicplayer;

import android.media.AudioFormat;
import android.media.MediaCodec;
import android.media.MediaExtractor;
import android.media.MediaFormat;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/**
 * Decodes an AAC/M4A (including Bilibili DASH .m4s) audio file into 16-bit PCM WAV
 * using only platform MediaExtractor + MediaCodec. No ffmpeg dependency.
 */
public final class WavTranscoder {
    private static final int TIMEOUT_US = 10000;

    public interface Progress {
        void onProgress(int percent);
    }

    private WavTranscoder() {
    }

    /**
     * Decode {@code src} and write a RIFF/WAVE file to {@code dst}.
     * Keeps the source sample rate / channel count; output is always PCM 16-bit.
     */
    public static void transcodeToWav(File src, File dst, long durationUs, String title, String artist,
                                      Progress progress) throws IOException {
        MediaExtractor extractor = new MediaExtractor();
        MediaCodec codec = null;
        FileOutputStream fos = null;
        boolean ok = false;
        try {
            extractor.setDataSource(src.getAbsolutePath());
            int audioTrack = -1;
            MediaFormat inputFormat = null;
            for (int i = 0; i < extractor.getTrackCount(); i++) {
                MediaFormat f = extractor.getTrackFormat(i);
                String mime = f.getString(MediaFormat.KEY_MIME);
                if (mime != null && mime.startsWith("audio/")) {
                    audioTrack = i;
                    inputFormat = f;
                    break;
                }
            }
            if (audioTrack < 0 || inputFormat == null) {
                throw new IOException("文件中没有音频轨道");
            }
            extractor.selectTrack(audioTrack);
            String mime = inputFormat.getString(MediaFormat.KEY_MIME);

            codec = MediaCodec.createDecoderByType(mime);
            codec.configure(inputFormat, null, null, 0);
            codec.start();

            int sampleRate = inputFormat.containsKey(MediaFormat.KEY_SAMPLE_RATE)
                    ? inputFormat.getInteger(MediaFormat.KEY_SAMPLE_RATE) : 44100;
            int channels = inputFormat.containsKey(MediaFormat.KEY_CHANNEL_COUNT)
                    ? inputFormat.getInteger(MediaFormat.KEY_CHANNEL_COUNT) : 2;
            int pcmEncoding = AudioFormat.ENCODING_PCM_16BIT;

            fos = new FileOutputStream(dst);
            fos.write(new byte[44]); // WAV header placeholder, patched at the end
            long dataBytes = 0;
            long lastReport = 0;

            boolean inputDone = false;
            boolean outputDone = false;
            int idleLoops = 0;
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            byte[] scratch = new byte[64 * 1024];

            while (!outputDone) {
                if (!inputDone) {
                    int inIdx = codec.dequeueInputBuffer(TIMEOUT_US);
                    if (inIdx >= 0) {
                        ByteBuffer ib = codec.getInputBuffer(inIdx);
                        if (ib == null) {
                            throw new IOException("解码器输入缓冲区不可用");
                        }
                        int size = extractor.readSampleData(ib, 0);
                        if (size < 0) {
                            codec.queueInputBuffer(inIdx, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
                            inputDone = true;
                        } else {
                            long t = extractor.getSampleTime();
                            codec.queueInputBuffer(inIdx, 0, size, t, 0);
                            extractor.advance();
                        }
                    }
                }

                int outIdx = codec.dequeueOutputBuffer(info, TIMEOUT_US);
                if (outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    MediaFormat outFmt = codec.getOutputFormat();
                    if (outFmt.containsKey(MediaFormat.KEY_SAMPLE_RATE)) {
                        sampleRate = outFmt.getInteger(MediaFormat.KEY_SAMPLE_RATE);
                    }
                    if (outFmt.containsKey(MediaFormat.KEY_CHANNEL_COUNT)) {
                        channels = outFmt.getInteger(MediaFormat.KEY_CHANNEL_COUNT);
                    }
                    if (outFmt.containsKey(MediaFormat.KEY_PCM_ENCODING)) {
                        pcmEncoding = outFmt.getInteger(MediaFormat.KEY_PCM_ENCODING);
                    }
                    idleLoops = 0;
                } else if (outIdx >= 0) {
                    idleLoops = 0;
                    if (info.size > 0) {
                        ByteBuffer ob = codec.getOutputBuffer(outIdx);
                        if (ob != null) {
                            ob.position(info.offset);
                            ob.limit(info.offset + info.size);
                            if (pcmEncoding == AudioFormat.ENCODING_PCM_FLOAT) {
                                ByteBuffer le = ob.slice().order(ByteOrder.LITTLE_ENDIAN);
                                int samples = info.size / 4;
                                if (scratch.length < samples * 2) {
                                    scratch = new byte[samples * 2];
                                }
                                for (int i = 0; i < samples; i++) {
                                    float f = le.getFloat();
                                    int v = Math.round(f * 32767f);
                                    if (v > 32767) v = 32767;
                                    if (v < -32768) v = -32768;
                                    scratch[i * 2] = (byte) (v & 0xFF);
                                    scratch[i * 2 + 1] = (byte) ((v >> 8) & 0xFF);
                                }
                                fos.write(scratch, 0, samples * 2);
                                dataBytes += samples * 2;
                            } else {
                                int n = info.size;
                                int off = 0;
                                while (n > 0) {
                                    int step = Math.min(n, scratch.length);
                                    ob.get(scratch, 0, step);
                                    fos.write(scratch, 0, step);
                                    n -= step;
                                    off += step;
                                }
                                dataBytes += off;
                            }
                        }
                    }
                    codec.releaseOutputBuffer(outIdx, false);
                    if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) {
                        outputDone = true;
                    }
                    if (progress != null && durationUs > 0) {
                        long curUs = info.presentationTimeUs;
                        if (curUs - lastReport >= 500_000L || outputDone) {
                            lastReport = curUs;
                            int pct = (int) Math.max(0, Math.min(100, curUs * 100 / durationUs));
                            progress.onProgress(pct);
                        }
                    }
                } else {
                    idleLoops++;
                    if (idleLoops > 600) { // ~6s without progress
                        throw new IOException("音频解码超时");
                    }
                }
            }

            fos.flush();
            fos.close();
            fos = null;
            if (dataBytes <= 0) {
                throw new IOException("音频解码结果为空");
            }
            long extra = appendInfoChunk(dst, title, artist);
            writeHeader(dst, dataBytes, extra, sampleRate, channels);
            ok = true;
        } finally {
            if (fos != null) {
                try {
                    fos.close();
                } catch (IOException ignored) {
                }
            }
            if (codec != null) {
                try {
                    codec.stop();
                } catch (Exception ignored) {
                }
                try {
                    codec.release();
                } catch (Exception ignored) {
                }
            }
            try {
                extractor.release();
            } catch (Exception ignored) {
            }
            if (!ok) {
                //noinspection ResultOfMethodCallIgnored
                dst.delete();
            }
        }
    }

    /**
     * Append a RIFF LIST/INFO chunk (INAM title, IART artist) after the PCM data.
     * Returns the number of bytes appended so the RIFF size can be patched.
     */
    private static long appendInfoChunk(File file, String title, String artist) throws IOException {
        java.io.ByteArrayOutputStream info = new java.io.ByteArrayOutputStream();
        appendInfoField(info, "INAM", title);
        appendInfoField(info, "IART", artist);
        if (info.size() == 0) {
            return 0;
        }
        java.io.ByteArrayOutputStream chunk = new java.io.ByteArrayOutputStream();
        chunk.write(new byte[]{'L', 'I', 'S', 'T'});
        writeIntLE(chunk, 4 + info.size());
        chunk.write(new byte[]{'I', 'N', 'F', 'O'});
        chunk.write(info.toByteArray());
        byte[] bytes = chunk.toByteArray();
        try (FileOutputStream fos = new FileOutputStream(file, true)) {
            fos.write(bytes);
        }
        return bytes.length;
    }

    private static void appendInfoField(java.io.ByteArrayOutputStream out, String id, String value) throws IOException {
        if (value == null) {
            return;
        }
        String v = value.trim();
        if (v.isEmpty()) {
            return;
        }
        byte[] data = v.getBytes("UTF-8");
        out.write(id.getBytes("US-ASCII"));
        writeIntLE(out, data.length + 1); // NUL terminator
        out.write(data);
        out.write(0);
        if (((data.length + 1) & 1) != 0) {
            out.write(0); // word alignment
        }
    }

    private static void writeIntLE(java.io.ByteArrayOutputStream out, int v) {
        out.write(v & 0xFF);
        out.write((v >> 8) & 0xFF);
        out.write((v >> 16) & 0xFF);
        out.write((v >> 24) & 0xFF);
    }

    private static void writeHeader(File file, long dataBytes, long extraBytes, int sampleRate, int channels) throws IOException {
        try (RandomAccessFile raf = new RandomAccessFile(file, "rw")) {
            raf.seek(0);
            raf.writeBytes("RIFF");
            writeIntLE(raf, (int) (36 + dataBytes + extraBytes));
            raf.writeBytes("WAVE");
            raf.writeBytes("fmt ");
            writeIntLE(raf, 16);
            writeShortLE(raf, 1); // PCM
            writeShortLE(raf, channels);
            writeIntLE(raf, sampleRate);
            writeIntLE(raf, sampleRate * channels * 2);
            writeShortLE(raf, channels * 2);
            writeShortLE(raf, 16);
            raf.writeBytes("data");
            writeIntLE(raf, (int) dataBytes);
        }
    }

    private static void writeIntLE(RandomAccessFile raf, int v) throws IOException {
        raf.write(v & 0xFF);
        raf.write((v >> 8) & 0xFF);
        raf.write((v >> 16) & 0xFF);
        raf.write((v >> 24) & 0xFF);
    }

    private static void writeShortLE(RandomAccessFile raf, int v) throws IOException {
        raf.write(v & 0xFF);
        raf.write((v >> 8) & 0xFF);
    }
}
