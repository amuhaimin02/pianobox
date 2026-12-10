#define _POSIX_C_SOURCE 200809L

#include "cues.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t read_le16(const unsigned char *bytes)
{
    return (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8;
}

static uint32_t read_le32(const unsigned char *bytes)
{
    return read_le16(bytes) | read_le16(bytes + 2) << 16;
}

static bool read_wav_header(FILE *file, uint32_t *rate, size_t *frames, unsigned *channels)
{
    unsigned char header[12];
    if (fread(header, sizeof header, 1, file) != 1 ||
        memcmp(header, "RIFF", 4) != 0 || memcmp(header + 8, "WAVE", 4) != 0)
        return false;

    uint32_t remaining = read_le32(header + 4);
    if (remaining < 4)
        return false;
    remaining -= 4;

    unsigned file_channels = 0;
    unsigned block_align = 0;
    unsigned char chunk[8];
    while (remaining >= sizeof chunk && fread(chunk, sizeof chunk, 1, file) == 1) {
        remaining -= sizeof chunk;
        const uint32_t size = read_le32(chunk + 4);
        const uint64_t padded = (uint64_t)size + (size & 1);
        if (padded > remaining)
            return false;
        remaining -= padded;

        if (memcmp(chunk, "data", 4) == 0) {
            if (file_channels == 0 || block_align == 0 || size == 0 || size % block_align != 0)
                return false;
            *channels = file_channels;
            *frames = size / block_align;
            return *rate != 0;
        }

        off_t skip = (off_t)padded;
        if (memcmp(chunk, "fmt ", 4) == 0) {
            unsigned char format[16];
            if (size < sizeof format || fread(format, sizeof format, 1, file) != 1 ||
                read_le16(format) != 1 || read_le16(format + 14) != 16)
                return false;
            file_channels = read_le16(format + 2);
            block_align = read_le16(format + 12);
            if ((file_channels != 1 && file_channels != 2) ||
                block_align != file_channels * 2)
                return false;
            *rate = read_le32(format + 4);
            skip -= sizeof format;
        }
        if (fseeko(file, skip, SEEK_CUR) != 0)
            return false;
    }
    return false;
}

static float pcm_sample(const unsigned char *bytes)
{
    int32_t value = read_le16(bytes);
    if (value >= 32768)
        value -= 65536;
    return value / 32768.0f;
}

bool cue_load(struct cue_sample *sample, const char *path, uint32_t rate)
{
    FILE *file = fopen(path, "rb");
    if (file == NULL) {
        perror(path);
        return false;
    }

    float (*source)[2] = NULL;
    uint32_t source_rate = 0;
    size_t source_frames;
    unsigned channels = 0;
    if (!read_wav_header(file, &source_rate, &source_frames, &channels) ||
        source_frames > SIZE_MAX / sizeof *source)
        goto invalid;

    source = malloc(source_frames * sizeof *source);
    if (source == NULL)
        goto invalid;
    for (size_t frame = 0; frame < source_frames; ++frame) {
        unsigned char pcm[4];
        if (fread(pcm, channels * 2, 1, file) != 1)
            goto invalid;
        source[frame][0] = pcm_sample(pcm);
        source[frame][1] = channels == 2 ? pcm_sample(pcm + 2) : source[frame][0];
    }

    if (source_rate == rate) {
        sample->frames = source;
        sample->count = source_frames;
    } else {
        const uint64_t frames = ((uint64_t)source_frames * rate + source_rate - 1) / source_rate;
        if (frames == 0 || frames > SIZE_MAX / sizeof *sample->frames)
            goto invalid;
        sample->frames = malloc((size_t)frames * sizeof *sample->frames);
        if (sample->frames == NULL)
            goto invalid;
        sample->count = (size_t)frames;
        for (size_t frame = 0; frame < sample->count; ++frame) {
            const uint64_t position = (uint64_t)frame * source_rate;
            const size_t start = position / rate;
            const size_t end = start + (start + 1 < source_frames);
            const float fraction = (position % rate) / (float)rate;
            for (size_t channel = 0; channel < 2; ++channel) {
                const float first = source[start][channel];
                sample->frames[frame][channel] = first + (source[end][channel] - first) * fraction;
            }
        }
        free(source);
    }
    fclose(file);
    return true;

invalid:
    fprintf(stderr, "Could not load a mono or stereo 16-bit PCM WAV %s.\n", path);
    free(source);
    fclose(file);
    return false;
}

void cue_play(struct cues *cues, enum cue_kind kind, enum cue_sound sound, size_t delay)
{
    cues->voices[kind] = (struct cue_voice){.sample = &cues->samples[sound], .delay = delay};
}

void cue_stop(struct cues *cues)
{
    memset(cues->voices, 0, sizeof cues->voices);
}

void cue_mix(struct cues *cues, float *left, float *right, size_t frames)
{
    const float gain = 0.25f;
    for (size_t kind = 0; kind < CUE_KIND_COUNT; ++kind) {
        struct cue_voice *voice = &cues->voices[kind];
        if (voice->sample == NULL)
            continue;
        const size_t start = voice->delay < frames ? voice->delay : frames;
        voice->delay -= start;
        const size_t remaining = voice->sample->count - voice->position;
        const size_t count = remaining < frames - start ? remaining : frames - start;
        for (size_t frame = 0; frame < count; ++frame) {
            left[start + frame] += gain * voice->sample->frames[voice->position + frame][0];
            right[start + frame] += gain * voice->sample->frames[voice->position + frame][1];
        }
        voice->position += count;
        if (voice->position == voice->sample->count)
            voice->sample = NULL;
    }
}
