#pragma once

#include "engine.hpp"

#include <optional>
#include <string>

#include <json-c/json.h>

namespace sound {

namespace fs = std::filesystem;

inline json_object* member(json_object* object, const char* name) {
    json_object* value = nullptr;
    return object && json_object_object_get_ex(object, name, &value) ? value : nullptr;
}

inline std::string string_value(json_object* value) {
    const auto* text = json_object_get_string(value);
    return text ? text : "";
}

inline float number_member(json_object* object, const char* name, float fallback = 0.0f) {
    auto* value = member(object, name);
    return value ? static_cast<float>(json_object_get_double(value)) : fallback;
}

inline int int_member(json_object* object, const char* name, int fallback = 0) {
    auto* value = member(object, name);
    return value ? json_object_get_int(value) : fallback;
}

inline int octave_shift(json_object* object) {
    auto* value = member(object, "octave_shift");
    return value && json_object_is_type(value, json_type_int)
        ? std::clamp(json_object_get_int(value), -3, 3) : 0;
}

inline PedalFunction pedal_function(json_object* value) {
    const auto name = string_value(value);
    if (name == "una_corda")
        return PedalFunction::UnaCorda;
    if (name == "sostenuto")
        return PedalFunction::Sostenuto;
    if (name == "none")
        return PedalFunction::None;
    return PedalFunction::Sustain;
}

inline int parse_kind(json_object* value) {
    const auto kind = string_value(value);
    if (kind == "instrument")
        return SelectionInstrument;
    if (kind == "preset")
        return SelectionPreset;
    return SelectionNone;
}

struct SlotSpec {
    float gain_db{};
    std::string relative;
    int octave_shift{};
};

struct LoadSpec {
    int kind{SelectionNone};
    int id{};
    int split{};
    std::array<std::optional<SlotSpec>, 3> slots;
};

inline bool build_spec(json_object* config, int kind, int id, LoadSpec& spec,
                std::string& error) {
    const auto find = [config](const char* table, int identifier) {
        return member(member(config, table), std::to_string(identifier).c_str());
    };
    spec.kind = kind;
    spec.id = id;
    if (kind == SelectionNone)
        return true;
    if (kind == SelectionInstrument) {
        auto* item = find("instruments", id);
        if (!id || !item) {
            error = "This instrument is no longer in the saved library.";
            return false;
        }
        spec.slots[Performance::Upper1] = SlotSpec{
            number_member(item, "gain_db"), string_value(member(item, "path")), octave_shift(item),
        };
        return true;
    }
    if (kind != SelectionPreset) {
        error = "Unknown sound selection.";
        return false;
    }
    auto* item = find("presets", id);
    if (!id || !item) {
        error = "This preset is no longer in the saved library.";
        return false;
    }
    spec.split = int_member(item, "split");
    if (spec.split < 1 || spec.split > 127)
        spec.split = 60;
    static constexpr const char* names[]{"upper1", "upper2", "lower"};
    auto* slots = member(item, "slots");
    for (unsigned index = 0; index < spec.slots.size(); ++index) {
        auto* slot = member(slots, names[index]);
        if (!slot)
            continue;
        const int instrument_id = int_member(slot, "instrument");
        auto* item = find("instruments", instrument_id);
        if (!instrument_id || !item) {
            error = "An instrument in this preset is no longer in the saved library.";
            return false;
        }
        spec.slots[index] = SlotSpec{
            number_member(item, "gain_db") + number_member(slot, "gain_db"),
            string_value(member(item, "path")),
            octave_shift(item) + octave_shift(slot),
        };
    }
    if (!spec.slots[Performance::Upper1]) {
        error = "The preset has no Upper 1 instrument.";
        return false;
    }
    return true;
}

inline bool build_preview_spec(json_object* config, json_object* request, LoadSpec& spec,
                               std::string& error) {
    if (auto* selection = member(request, "selection")) {
        const int kind = parse_kind(member(selection, "kind"));
        const int id = int_member(selection, "id");
        if (kind == SelectionNone || !id) {
            error = "Choose a sound to preview.";
            return false;
        }
        return build_spec(config, kind, id, spec, error);
    }
    auto* sample = member(request, "sample");
    if (!sample) {
        error = "Choose a sound to preview.";
        return false;
    }
    const std::string library = string_value(member(sample, "library"));
    const std::string path = string_value(member(sample, "path"));
    const auto escapes = [](const std::string& value) {
        const fs::path candidate(value);
        return value.empty() || candidate.is_absolute() ||
            std::any_of(candidate.begin(), candidate.end(),
                        [](const fs::path& part) { return part == ".."; });
    };
    if (escapes(library) || escapes(path) || fs::path(library).has_parent_path()) {
        error = "Choose a playable sample.";
        return false;
    }
    spec.kind = SelectionInstrument;
    spec.slots[Performance::Upper1] = SlotSpec{
        std::clamp(number_member(sample, "gain_db"), -20.0f, 20.0f),
        library + "/" + path, octave_shift(sample),
    };
    return true;
}

inline std::unique_ptr<Performance> load_performance(const LoadSpec& spec, const fs::path& root,
                                              unsigned rate, unsigned block,
                                              unsigned polyphony, bool cue_on_switch = false) {
    auto performance = std::make_unique<Performance>(spec.kind, spec.id);
    performance->split = spec.split;
    performance->cue_on_switch = cue_on_switch;
    if (spec.kind == SelectionNone)
        return performance;
    const auto canonical_root = fs::canonical(root);
    for (unsigned index = 0; index < spec.slots.size(); ++index) {
        const auto& slot = spec.slots[index];
        if (!slot)
            continue;
        fs::path relative = slot->relative;
        if (relative.empty() || relative.is_absolute()) {
            throw std::runtime_error("The instrument path is outside the sample library.");
        }
        const auto path = fs::canonical(root / relative);
        const auto library = fs::canonical(root / *relative.begin());
        const auto library_inside = library.lexically_relative(canonical_root);
        const auto inside = path.lexically_relative(library);
        if (library_inside.empty() || *library_inside.begin() == ".." ||
            inside.empty() || *inside.begin() == ".." || !fs::is_regular_file(path)) {
            throw std::runtime_error("The instrument is outside the sample library or missing.");
        }
        performance->slots[index].patch = std::make_unique<Patch>(path, rate, block, polyphony);
        performance->slots[index].gain = std::pow(10.0f, slot->gain_db / 20.0f);
        performance->slots[index].octave_shift = slot->octave_shift;
    }
    return performance;
}

inline void read_velocity_curve(json_object* table, std::array<unsigned char, 128>& curve) {
    for (unsigned i = 0; i < curve.size(); ++i) {
        auto* point = table && json_object_is_type(table, json_type_array) ?
            json_object_array_get_idx(table, i) : nullptr;
        curve[i] = point ? std::clamp(json_object_get_int(point), 1, 127) : i;
    }
}

inline void read_velocity_response(json_object* velocity, VelocityResponse& response) {
    read_velocity_curve(member(velocity, "white"), response.white);
    read_velocity_curve(member(velocity, "black"), response.black);
    response.bass_treble = std::clamp(int_member(velocity, "bass_treble"), 0, 100);
}

inline void read_pedal_functions(json_object* config, std::array<PedalFunction, 3>& pedals) {
    auto* functions = member(member(config, "controls"), "pedal_functions");
    const char* numbers[]{"64", "66", "67"};
    for (unsigned i = 0; i < pedals.size(); ++i)
        if (auto* function = member(functions, numbers[i]))
            pedals[i] = pedal_function(function);
}

} // namespace sound
