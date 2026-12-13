#ifndef PIANOBOX_METRONOME_H
#define PIANOBOX_METRONOME_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "cues.h"

/* Keep in sync with hub/runtime/metronome.py. */
enum { METRONOME_SOUND_COUNT = 60, METRONOME_VOICE_COUNT = 16 };
enum { METRONOME_BPM_MIN = 30, METRONOME_BPM_MAX = 500 };
enum { METRONOME_BEATS_MIN = 0, METRONOME_BEATS_MAX = 16 };

struct metronome_voice {
    const struct cue_sample *sample;
    float gain;
    size_t position;
    size_t delay;
};

struct metronome {
    struct cue_sample samples[METRONOME_SOUND_COUNT][2]; /* accent (hi), regular (lo) */
    struct metronome_voice voices[METRONOME_VOICE_COUNT];
    double phase;
    double step;
    unsigned rate;
    unsigned bpm;
    unsigned beats;
    unsigned sound;
    unsigned beat;
    unsigned next_voice;
    float gain;
    bool running;
};

bool metronome_load(struct metronome *metronome, const char *assets, unsigned rate);
void metronome_configure(struct metronome *metronome, unsigned bpm, unsigned beats,
                         unsigned sound, float gain);
void metronome_set_running(struct metronome *metronome, bool running);
void metronome_process(struct metronome *metronome, float *left, float *right, size_t frames);
void metronome_free(struct metronome *metronome);

#endif
