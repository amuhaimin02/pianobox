#define _POSIX_C_SOURCE 200809L

#include "metronome.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Ordered like METRONOME_SOUNDS in hub/runtime/metronome.py. */
static const char *const names[METRONOME_SOUND_COUNT][2] = {
    {"Perc_MetronomeQuartz_hi.wav", "Perc_MetronomeQuartz_lo.wav"},
    {"Perc_Can_hi.wav", "Perc_Can_lo.wav"},
    {"Perc_Castanet_hi.wav", "Perc_Castanet_lo.wav"},
    {"Perc_Chair_hi.wav", "Perc_Chair_lo.wav"},
    {"Perc_Clackhead_hi.wav", "Perc_Clackhead_lo.wav"},
    {"Perc_Clap_hi.wav", "Perc_Clap_lo.wav"},
    {"Perc_ClickToy_hi.wav", "Perc_ClickToy_lo.wav"},
    {"Perc_Glass_hi.wav", "Perc_Glass_lo.wav"},
    {"Perc_HeadKnock_hi.wav", "Perc_HeadKnock_lo.wav"},
    {"Perc_Keyboard_hi.wav", "Perc_Keyboard_lo.wav"},
    {"Perc_Metal_hi.wav", "Perc_Metal_lo.wav"},
    {"Perc_MouthPop_hi.wav", "Perc_MouthPop_lo.wav"},
    {"Perc_MusicStand_hi.wav", "Perc_MusicStand_lo.wav"},
    {"Perc_PracticePad_hi.wav", "Perc_PracticePad_lo.wav"},
    {"Perc_Snap_hi.wav", "Perc_Snap_lo.wav"},
    {"Perc_Squeak_hi.wav", "Perc_Squeak_lo.wav"},
    {"Perc_Stick_hi.wav", "Perc_Stick_lo.wav"},
    {"Perc_Tamb_A_hi.wav", "Perc_Tamb_A_lo.wav"},
    {"Perc_Tamb_B_hi.wav", "Perc_Tamb_B_lo.wav"},
    {"Perc_Tamb_C_hi.wav", "Perc_Tamb_C_lo.wav"},
    {"Perc_Tamb_D_hi.wav", "Perc_Tamb_D_lo.wav"},
    {"Perc_Teeth_hi.wav", "Perc_Teeth_lo.wav"},
    {"Perc_Tongue_hi.wav", "Perc_Tongue_lo.wav"},
    {"Perc_TrashCan_hi.wav", "Perc_TrashCan_lo.wav"},
    {"Perc_WhistleParty_hi.wav", "Perc_WhistleParty_lo.wav"},
    {"Perc_WhistleRef_hi.wav", "Perc_WhistleRef_lo.wav"},
    {"Synth_Bell_A_hi.wav", "Synth_Bell_A_lo.wav"},
    {"Synth_Bell_B_hi.wav", "Synth_Bell_B_lo.wav"},
    {"Synth_Block_A_hi.wav", "Synth_Block_A_lo.wav"},
    {"Synth_Block_B_hi.wav", "Synth_Block_B_lo.wav"},
    {"Synth_Block_C_hi.wav", "Synth_Block_C_lo.wav"},
    {"Synth_Block_D_hi.wav", "Synth_Block_D_lo.wav"},
    {"Synth_Block_E_hi.wav", "Synth_Block_E_lo.wav"},
    {"Synth_Block_F_hi.wav", "Synth_Block_F_lo.wav"},
    {"Synth_Block_G_hi.wav", "Synth_Block_G_lo.wav"},
    {"Synth_Block_H_hi.wav", "Synth_Block_H_lo.wav"},
    {"Synth_Sine_A_hi.wav", "Synth_Sine_A_lo.wav"},
    {"Synth_Sine_B_hi.wav", "Synth_Sine_B_lo.wav"},
    {"Synth_Sine_C_hi.wav", "Synth_Sine_C_lo.wav"},
    {"Synth_Sine_D_hi.wav", "Synth_Sine_D_lo.wav"},
    {"Synth_Sine_E_hi.wav", "Synth_Sine_E_lo.wav"},
    {"Synth_Sine_F_hi.wav", "Synth_Sine_F_lo.wav"},
    {"Synth_Square_A_hi.wav", "Synth_Square_A_lo.wav"},
    {"Synth_Square_B_hi.wav", "Synth_Square_B_lo.wav"},
    {"Synth_Square_C_hi.wav", "Synth_Square_C_lo.wav"},
    {"Synth_Square_D_hi.wav", "Synth_Square_D_lo.wav"},
    {"Synth_Square_E_hi.wav", "Synth_Square_E_lo.wav"},
    {"Synth_Tick_A_hi.wav", "Synth_Tick_A_lo.wav"},
    {"Synth_Tick_B_hi.wav", "Synth_Tick_B_lo.wav"},
    {"Synth_Tick_C_hi.wav", "Synth_Tick_C_lo.wav"},
    {"Synth_Tick_D_hi.wav", "Synth_Tick_D_lo.wav"},
    {"Synth_Tick_E_hi.wav", "Synth_Tick_E_lo.wav"},
    {"Synth_Tick_F_hi.wav", "Synth_Tick_F_lo.wav"},
    {"Synth_Tick_G_hi.wav", "Synth_Tick_G_lo.wav"},
    {"Synth_Tick_H_hi.wav", "Synth_Tick_H_lo.wav"},
    {"Synth_Weird_A_hi.wav", "Synth_Weird_A_lo.wav"},
    {"Synth_Weird_B_hi.wav", "Synth_Weird_B_lo.wav"},
    {"Synth_Weird_C_hi.wav", "Synth_Weird_C_lo.wav"},
    {"Synth_Weird_D_hi.wav", "Synth_Weird_D_lo.wav"},
    {"Synth_Weird_E_hi.wav", "Synth_Weird_E_lo.wav"},
};

/* One gain keeps the set balanced at full metronome volume; quieter
   recordings such as Tick H stay quieter by design. */
static const float sample_gain = 0.55f;

static unsigned clamp_value(unsigned value, unsigned minimum, unsigned maximum)
{
    if (value < minimum)
        return minimum;
    if (value > maximum)
        return maximum;
    return value;
}

bool metronome_load(struct metronome *metronome, const char *assets, unsigned rate)
{
    memset(metronome, 0, sizeof *metronome);
    if (rate == 0)
        return false;
    metronome->rate = rate;
    metronome->bpm = 120;
    metronome->beats = 4;
    metronome->sound = 0;
    metronome->gain = 1.0f;
    metronome->step = 120.0 / (60.0 * rate);

    bool ok = true;
    for (unsigned sound = 0; sound < METRONOME_SOUND_COUNT; ++sound) {
        for (unsigned accent = 0; accent < 2; ++accent) {
            char path[4096];
            const int length = snprintf(path, sizeof path, "%s/metronomes/%s",
                                        assets, names[sound][accent]);
            if (length < 0 || (size_t)length >= sizeof path ||
                !cue_load(&metronome->samples[sound][accent], path, rate))
                ok = false;
        }
    }
    return ok;
}

void metronome_configure(struct metronome *metronome, unsigned bpm, unsigned beats,
                         unsigned sound, float gain)
{
    bpm = clamp_value(bpm, METRONOME_BPM_MIN, METRONOME_BPM_MAX);
    beats = clamp_value(beats, METRONOME_BEATS_MIN, METRONOME_BEATS_MAX);
    sound = clamp_value(sound, 1, METRONOME_SOUND_COUNT) - 1;
    if (gain < 0.0f)
        gain = 0.0f;
    if (gain > 1.0f)
        gain = 1.0f;

    if (metronome->beats != beats) {
        metronome->beats = beats;
        metronome->beat = 0;
    }
    if (metronome->bpm != bpm) {
        metronome->bpm = bpm;
        if (metronome->rate)
            metronome->step = bpm / (60.0 * metronome->rate);
    }
    metronome->sound = sound;
    metronome->gain = gain;
}

void metronome_set_running(struct metronome *metronome, bool running)
{
    if (metronome->running == running)
        return;
    metronome->running = running;
    if (running) {
        metronome->phase = 1.0;
        metronome->beat = 0;
    } else {
        memset(metronome->voices, 0, sizeof metronome->voices);
    }
}

static void click(struct metronome *metronome, size_t delay)
{
    const unsigned accent = metronome->beats > 0 && metronome->beat % metronome->beats == 0 ? 0 : 1;
    const struct cue_sample *sample = &metronome->samples[metronome->sound][accent];
    if (sample->count == 0)
        return;

    struct metronome_voice *voice = NULL;
    for (unsigned index = 0; index < METRONOME_VOICE_COUNT; ++index) {
        if (metronome->voices[index].sample == NULL) {
            voice = &metronome->voices[index];
            break;
        }
    }
    if (voice == NULL)
        voice = &metronome->voices[metronome->next_voice++ % METRONOME_VOICE_COUNT];

    voice->sample = sample;
    voice->gain = sample_gain;
    voice->position = 0;
    voice->delay = delay;
}

static void mix_voices(struct metronome *metronome, float *left, float *right, size_t frames)
{
    for (unsigned index = 0; index < METRONOME_VOICE_COUNT; ++index) {
        struct metronome_voice *voice = &metronome->voices[index];
        if (voice->sample == NULL)
            continue;
        const size_t start = voice->delay < frames ? voice->delay : frames;
        voice->delay -= start;
        const size_t remaining = voice->sample->count - voice->position;
        const size_t count = remaining < frames - start ? remaining : frames - start;
        const float gain = voice->gain * metronome->gain;
        for (size_t frame = 0; frame < count; ++frame) {
            left[start + frame] += gain * voice->sample->frames[voice->position + frame][0];
            right[start + frame] += gain * voice->sample->frames[voice->position + frame][1];
        }
        voice->position += count;
        if (voice->position == voice->sample->count)
            voice->sample = NULL;
    }
}

void metronome_process(struct metronome *metronome, float *left, float *right, size_t frames)
{
    if (metronome->running) {
        for (size_t frame = 0; frame < frames; ++frame) {
            while (metronome->phase >= 1.0) {
                click(metronome, frame);
                ++metronome->beat;
                metronome->phase -= 1.0;
            }
            metronome->phase += metronome->step;
        }
    }
    mix_voices(metronome, left, right, frames);
}

void metronome_free(struct metronome *metronome)
{
    for (unsigned sound = 0; sound < METRONOME_SOUND_COUNT; ++sound) {
        for (unsigned accent = 0; accent < 2; ++accent) {
            free(metronome->samples[sound][accent].frames);
            metronome->samples[sound][accent].frames = NULL;
            metronome->samples[sound][accent].count = 0;
        }
    }
    memset(metronome->voices, 0, sizeof metronome->voices);
}
