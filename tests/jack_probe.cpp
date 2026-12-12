#include <atomic>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <iostream>
#include <string>
#include <thread>

#include <jack/jack.h>
#include <jack/midiport.h>

struct Probe {
    jack_port_t* midi;
    jack_port_t* audio;
    std::atomic<unsigned> event{};
    std::atomic<int> peak{};
};

int process(jack_nframes_t frames, void* context) {
    auto& probe = *static_cast<Probe*>(context);
    auto* midi = jack_port_get_buffer(probe.midi, frames);
    jack_midi_clear_buffer(midi);
    if (unsigned input = probe.event.exchange(0)) {
        unsigned char bytes[]{static_cast<unsigned char>(input >> 16),
                              static_cast<unsigned char>(input >> 8), static_cast<unsigned char>(input)};
        jack_midi_event_write(midi, 0, bytes, sizeof(bytes));
    }
    auto* audio = static_cast<float*>(jack_port_get_buffer(probe.audio, frames));
    int peak = 0;
    for (unsigned i = 0; i < frames; ++i)
        peak = std::max(peak, static_cast<int>(std::abs(audio[i]) * 10000));
    int previous = probe.peak.load();
    while (previous < peak && !probe.peak.compare_exchange_weak(previous, peak)) {}
    return 0;
}

int main() {
    auto* client = jack_client_open("pianobox-test", JackNoStartServer, nullptr);
    if (!client)
        return 1;
    Probe probe{jack_port_register(client, "keyboard", JACK_DEFAULT_MIDI_TYPE, JackPortIsOutput, 0),
                jack_port_register(client, "monitor", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0)};
    jack_set_process_callback(client, process, &probe);
    if (jack_activate(client) || jack_connect(client, "pianobox-engine:out_L", jack_port_name(probe.audio)))
        return 1;
    std::cout << "ready" << std::endl;
    std::string line;
    while (std::getline(std::cin, line)) {
        if (line == "peak")
            std::cout << probe.peak.exchange(0) << std::endl;
        else {
            probe.event = std::stoul(line, nullptr, 16);
            // Let the audio callback consume this event so back-to-back sends stay ordered.
            while (probe.event.load() != 0)
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            std::cout << "ok" << std::endl;
        }
    }
    jack_client_close(client);
}
