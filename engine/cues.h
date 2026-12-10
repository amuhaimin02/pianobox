#ifndef PIANOBOX_CUES_H
#define PIANOBOX_CUES_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum cue_sound { CUE_INFO, CUE_SUCCESS, CUE_ERROR, CUE_SOUND_COUNT };
enum cue_kind {
    VOLUME_CUE,
    SWITCH_READY_CUE,
    ACTION_CUE,
    SETTINGS_CUE,
    UI_CUE,
    CUE_KIND_COUNT,
};

struct cue_sample {
    float (*frames)[2];
    size_t count;
};

struct cue_voice {
    const struct cue_sample *sample;
    size_t position;
    size_t delay;
};

struct cues {
    struct cue_sample samples[CUE_SOUND_COUNT];
    struct cue_voice voices[CUE_KIND_COUNT];
};

bool cue_load(struct cue_sample *sample, const char *path, uint32_t rate);
void cue_play(struct cues *cues, enum cue_kind kind, enum cue_sound sound, size_t delay);
void cue_stop(struct cues *cues);
void cue_mix(struct cues *cues, float *left, float *right, size_t frames);

#endif
