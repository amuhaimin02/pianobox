#pragma once

#include <array>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

#include <lilv/lilv.h>
#include <lv2/atom/atom.h>
#include <lv2/urid/urid.h>

class Limiter {
public:
    explicit Limiter(unsigned rate) {
        world_ = lilv_world_new();
        if (!world_)
            throw std::runtime_error("Cannot initialize the LV2 host.");
        lilv_world_load_all(world_);
        auto* uri = lilv_new_uri(world_, "http://gareus.org/oss/lv2/dpl#stereo");
        const auto* plugin = lilv_plugins_get_by_uri(lilv_world_get_all_plugins(world_), uri);
        lilv_node_free(uri);
        if (plugin)
            instance_ = lilv_plugin_instantiate(plugin, rate, features_);
        if (!instance_) {
            lilv_world_free(world_);
            throw std::runtime_error("The x42 stereo LV2 limiter is unavailable.");
        }
        const std::array<const char*, 13> names = {"control", "notify", "enable", "gain", "threshold",
            "release", "truepeak", "level", "latency", "inL", "outL", "inR", "outR"};
        for (unsigned index = 0; index < names.size(); ++index) {
            auto* symbol = lilv_new_string(world_, names[index]);
            const auto* port = lilv_plugin_get_port_by_symbol(plugin, symbol);
            lilv_node_free(symbol);
            if (!port) {
                close();
                throw std::runtime_error("The x42 limiter is missing a required port.");
            }
            ports_[index] = lilv_port_get_index(plugin, port);
        }
        sequence_type_ = map_uri(this, LV2_ATOM__Sequence);
        input_.atom.type = sequence_type_;
        input_.atom.size = sizeof(LV2_Atom_Sequence_Body);
        connect(0, &input_);
        connect(1, &output_.head);
        for (unsigned i = 0; i < controls_.size(); ++i)
            connect(i + 2, &controls_[i]);
        lilv_instance_activate(instance_);
    }

    ~Limiter() { close(); }
    Limiter(const Limiter&) = delete;
    Limiter& operator=(const Limiter&) = delete;

    void process(float* left, float* right, float* out_left, float* out_right,
                 unsigned frames, float ceiling, float release, bool truepeak) {
        controls_[2] = ceiling;
        controls_[3] = release;
        controls_[4] = truepeak ? 1.0f : 0.0f;
        output_.head.atom.type = sequence_type_;
        output_.head.atom.size = sizeof(output_) - sizeof(LV2_Atom);
        connect(9, left);
        connect(10, out_left);
        connect(11, right);
        connect(12, out_right);
        lilv_instance_run(instance_, frames);
    }

private:
    static LV2_URID map_uri(LV2_URID_Map_Handle handle, const char* uri) {
        auto& uris = static_cast<Limiter*>(handle)->uris_;
        for (unsigned i = 0; i < uris.size(); ++i)
            if (uris[i] == uri)
                return i + 1;
        uris.push_back(uri);
        return uris.size();
    }

    void connect(unsigned port, void* value) { lilv_instance_connect_port(instance_, ports_[port], value); }

    void close() {
        lilv_instance_free(instance_);
        lilv_world_free(world_);
    }

    LilvWorld* world_{};
    LilvInstance* instance_{};
    std::array<uint32_t, 13> ports_{};
    std::array<float, 7> controls_{1.0f, 0.0f, -1.0f, 0.01f, 1.0f, 0.0f, 0.0f};
    LV2_Atom_Sequence input_{};
    struct alignas(8) { LV2_Atom_Sequence head{}; std::array<char, 4096> payload{}; } output_;
    LV2_URID sequence_type_{};
    std::vector<std::string> uris_;
    LV2_URID_Map map_{this, map_uri};
    LV2_Feature map_feature_{LV2_URID__map, &map_};
    const LV2_Feature* features_[2]{&map_feature_, nullptr};
};
