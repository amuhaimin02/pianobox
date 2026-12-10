#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace ble_midi {

inline constexpr char Service[] = "03b80e5a-ede8-4b33-a751-6ce34ec4c700";
inline constexpr char Characteristic[] = "7772e5db-3868-4112-a1a9-f2669d106bf3";
inline constexpr std::size_t MaxPacket = 512;

inline unsigned channel_size(unsigned status) {
    if (status < 0x80 || status >= 0xf0)
        return 0;
    const auto type = status & 0xf0;
    return type == 0xc0 || type == 0xd0 ? 2 : 3;
}

struct Message {
    std::array<std::uint8_t, 3> data{};
    unsigned size{};
    std::uint64_t time{};
};

class Decoder {
public:
    // The callback gets channel messages only after the entire packet validates.
    // The timestamp is in milliseconds, relative to the first event in the packet.
    template<class Emit>
    bool decode(const std::uint8_t* packet, std::size_t size, Emit emit) {
        if (size < 2 || size > MaxPacket || (packet[0] & 0xc0) != 0x80)
            return false;
        std::array<Message, MaxPacket> messages;
        unsigned count = 0;
        unsigned high = (packet[0] & 0x3f) << 7;
        unsigned low = 0, first_time = 0, time = 0;
        bool timed = false;
        bool sysex = in_sysex_;
        unsigned running = 0, remaining = 0;
        Message message;
        for (std::size_t i = 1; i < size;) {
            const bool timestamped = (packet[i] & 0x80) != 0;
            if (timestamped) {
                const unsigned next = packet[i++] & 0x7f;
                if (i == size)
                    return false;
                if (timed && next < low)
                    high += 128;
                low = next;
                time = high + low;
                if (!timed)
                    first_time = time;
                timed = true;
            }
            const unsigned byte = packet[i++];
            if (byte >= 0xf8) {
                if (!timestamped)
                    return false;
                continue;
            }
            if (sysex) {
                if (byte == 0xf7 && timestamped)
                    sysex = false;
                else if (byte >= 0x80 || timestamped)
                    return false;
                continue;
            }
            if (remaining && (byte >= 0x80 || timestamped))
                return false;
            if (byte >= 0x80) {
                if (!timestamped)
                    return false;
                running = channel_size(byte) ? byte : 0;
                if (running) {
                    message = {{static_cast<std::uint8_t>(byte), 0, 0},
                               channel_size(byte), time - first_time};
                    remaining = message.size - 1;
                } else {
                    message.size = 0;
                    sysex = byte == 0xf0;
                    remaining = byte == 0xf2 ? 2 : byte == 0xf1 || byte == 0xf3 ? 1 : 0;
                }
                continue;
            }
            if (!remaining) {
                if (!running)
                    return false;
                message = {{static_cast<std::uint8_t>(running), 0, 0},
                           channel_size(running), time - first_time};
                remaining = message.size - 1;
            }
            if (message.size)
                message.data[message.size - remaining] = static_cast<std::uint8_t>(byte);
            if (--remaining == 0 && message.size)
                messages[count++] = message;
        }
        if (remaining)
            return false;
        in_sysex_ = sysex;
        for (unsigned i = 0; i < count; ++i)
            emit(messages[i]);
        return true;
    }

private:
    bool in_sysex_{};
};

class Packet {
public:
    bool append(const Message& message, std::size_t limit) {
        const auto ms = message.time / 1000;
        const auto packet_size = size + message.size + (size ? 1 : 2);
        if (!message.size || message.size > message.data.size() || packet_size > limit ||
            packet_size > bytes.size() ||
            (size && (ms < first_ms_ || ms - first_ms_ >= 128)))
            return false;
        if (!size) {
            bytes[size++] = 0x80 | ((ms >> 7) & 0x3f);
            first_ms_ = ms;
        }
        bytes[size++] = 0x80 | (ms & 0x7f);
        for (unsigned i = 0; i < message.size; ++i)
            bytes[size++] = message.data[i];
        return true;
    }

    std::array<std::uint8_t, MaxPacket> bytes{};
    std::size_t size{};

private:
    std::uint64_t first_ms_{};
};

}
