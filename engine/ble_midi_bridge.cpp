#include "ble_midi.hpp"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <csignal>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <string>
#include <utility>

#include <gio/gio.h>
#include <glib-unix.h>
#include <jack/jack.h>
#include <jack/midiport.h>
#include <jack/ringbuffer.h>
#include <json-c/json.h>
#include <sys/socket.h>
#include <unistd.h>

namespace {
constexpr char Bluez[] = "org.bluez";
constexpr char Adapter[] = "org.bluez.Adapter1";
constexpr char Device[] = "org.bluez.Device1";
constexpr char Gatt[] = "org.bluez.GattManager1";
constexpr char Advertising[] = "org.bluez.LEAdvertisingManager1";
constexpr char Root[] = "/org/pianobox/midi";
constexpr char ServicePath[] = "/org/pianobox/midi/service";
constexpr char CharacteristicPath[] = "/org/pianobox/midi/service/io";
constexpr char DiscoveryPath[] = "/org/pianobox/midi_discovery";
constexpr char ReconnectPath[] = "/org/pianobox/midi_reconnect";

// A connected client needs a tight poll for BLE MIDI jitter. Advertising on
// its own does not, so idle bridges tick once a second instead of 250 times.
constexpr guint ConnectedTickMilliseconds = 4;
constexpr guint IdleTickMilliseconds = 1000;
constexpr gint64 AdapterRefreshMicroseconds = 1000000;

constexpr char ObjectsXml[] = R"(
<node>
  <interface name="org.freedesktop.DBus.ObjectManager">
    <method name="GetManagedObjects"><arg type="a{oa{sa{sv}}}" direction="out"/></method>
  </interface>
  <interface name="org.bluez.GattService1">
    <property name="UUID" type="s" access="read"/>
    <property name="Primary" type="b" access="read"/>
  </interface>
  <interface name="org.bluez.GattCharacteristic1">
    <property name="UUID" type="s" access="read"/>
    <property name="Service" type="o" access="read"/>
    <property name="Flags" type="as" access="read"/>
    <property name="NotifyAcquired" type="b" access="read"/>
    <property name="WriteAcquired" type="b" access="read"/>
    <method name="ReadValue">
      <arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/>
    </method>
    <method name="AcquireWrite">
      <arg type="a{sv}" direction="in"/><arg type="h" direction="out"/><arg type="q" direction="out"/>
    </method>
    <method name="AcquireNotify">
      <arg type="a{sv}" direction="in"/><arg type="h" direction="out"/><arg type="q" direction="out"/>
    </method>
  </interface>
</node>)";

constexpr char DiscoveryXml[] = R"(
<node><interface name="org.bluez.LEAdvertisement1">
  <method name="Release"/>
  <property name="Type" type="s" access="read"/>
  <property name="Discoverable" type="b" access="read"/>
  <property name="ServiceUUIDs" type="as" access="read"/>
  <property name="LocalName" type="s" access="read"/>
</interface></node>)";

// The reconnect advertisement carries the same name and service as the
// discovery one; without a local name, scanners fall back to the
// controller's firmware name (RTK_BT_5.0 on Realtek dongles) for this side.
constexpr char ReconnectXml[] = R"(
<node><interface name="org.bluez.LEAdvertisement1">
  <method name="Release"/>
  <property name="Type" type="s" access="read"/>
  <property name="Discoverable" type="b" access="read"/>
  <property name="ServiceUUIDs" type="as" access="read"/>
  <property name="LocalName" type="s" access="read"/>
</interface></node>)";

struct QueuedMessage {
    ble_midi::Message message;
    unsigned session;
};

class MidiQueue {
public:
    MidiQueue() : ring_(jack_ringbuffer_create(1024 * sizeof(QueuedMessage))) {
        if (!ring_)
            throw std::bad_alloc();
    }
    ~MidiQueue() { jack_ringbuffer_free(ring_); }

    bool push(const QueuedMessage& event) {
        if (jack_ringbuffer_write_space(ring_) < sizeof(event))
            return false;
        jack_ringbuffer_write(ring_, reinterpret_cast<const char*>(&event), sizeof(event));
        return true;
    }

    bool peek(QueuedMessage& event) {
        return jack_ringbuffer_peek(ring_, reinterpret_cast<char*>(&event), sizeof(event)) == sizeof(event);
    }

    void pop() { jack_ringbuffer_read_advance(ring_, sizeof(QueuedMessage)); }

private:
    jack_ringbuffer_t* ring_;
};

class JackMidi {
public:
    JackMidi() {
        // Separate JACK clients keep the two MIDI paths out of a graph cycle.
        try {
            open(in_, input_, "pianobox-midi-in", JackPortIsOutput, process_in);
            open(out_, output_, "pianobox-midi-out", JackPortIsInput, process_out);
        } catch (...) {
            close();
            throw;
        }
    }
    ~JackMidi() { close(); }

    void route(bool receiving, bool sending) {
        connect(in_, input_, "pianobox-engine:ble_midi_in", receiving, true, engine_in_);
        sending_ = connect(out_, output_, "pianobox-engine:ble_midi_out", sending, false, engine_out_);
    }

    void end_session() {
        reset_stream();
        route(false, false);
    }

    void reset_stream() { ++session; }

    bool sending() const { return sending_; }

    MidiQueue incoming, outgoing;
    std::atomic<unsigned> session{1};
    std::atomic<bool> overflow{false}, down{false};

private:
    void open(jack_client_t*& client, jack_port_t*& port, const char* name, unsigned flags,
              JackProcessCallback process) {
        client = jack_client_open(name, static_cast<jack_options_t>(JackNoStartServer | JackUseExactName),
                                  nullptr);
        if (!client)
            throw std::runtime_error("Could not connect Bluetooth MIDI to PianoBox JACK.");
        port = jack_port_register(client, "app", JACK_DEFAULT_MIDI_TYPE, flags, 0);
        if (!port || jack_set_process_callback(client, process, this))
            throw std::runtime_error("Could not create a Bluetooth MIDI JACK port.");
        jack_on_shutdown(client, [](void* data) { static_cast<JackMidi*>(data)->down = true; }, this);
        if (jack_activate(client))
            throw std::runtime_error("Could not activate a Bluetooth MIDI JACK client.");
    }

    void close() {
        for (auto* client : {in_, out_})
            if (client)
                jack_client_close(client);
    }

    bool connect(jack_client_t* client, jack_port_t* port, const char* engine, bool enable,
                 bool to_engine, jack_port_t*& cached_engine) {
        if (down)
            return false;
        // Resolve the engine port once, retrying while it is absent. The
        // handle is only an existence flag: the connected_to check below
        // still runs by name every tick so external changes are seen.
        if (!cached_engine)
            cached_engine = jack_port_by_name(client, engine);
        if (!cached_engine)
            return false;
        if (bool(jack_port_connected_to(port, engine)) == enable)
            return enable;
        const auto* bridge = jack_port_name(port);
        const auto* source = to_engine ? bridge : engine;
        const auto* target = to_engine ? engine : bridge;
        if (enable) {
            const int result = jack_connect(client, source, target);
            return result == 0 || result == EEXIST;
        }
        jack_disconnect(client, source, target);
        return false;
    }

    static int process_in(jack_nframes_t frames, void* data) {
        auto& self = *static_cast<JackMidi*>(data);
        auto* buffer = jack_port_get_buffer(self.input_, frames);
        jack_midi_clear_buffer(buffer);
        const auto frame = jack_last_frame_time(self.in_);
        const auto begin = jack_frames_to_time(self.in_, frame);
        const auto end = jack_frames_to_time(self.in_, frame + frames);
        const auto generation = self.session.load(std::memory_order_acquire);
        if (self.input_session_ != generation) {
            const unsigned char reset = 0xff;
            jack_midi_event_write(buffer, 0, &reset, 1);
            self.input_session_ = generation;
        }
        QueuedMessage queued;
        while (self.incoming.peek(queued)) {
            if (queued.session != generation) {
                self.incoming.pop();
                continue;
            }
            const auto& message = queued.message;
            if (message.time >= end)
                break;
            const auto offset = message.time <= begin ? 0 : std::min(
                jack_time_to_frames(self.in_, message.time) - frame, frames - 1);
            if (jack_midi_event_write(buffer, offset, message.data.data(), message.size)) {
                self.overflow = true;
                break;
            }
            self.incoming.pop();
        }
        return 0;
    }

    static int process_out(jack_nframes_t frames, void* data) {
        auto& self = *static_cast<JackMidi*>(data);
        auto* buffer = jack_port_get_buffer(self.output_, frames);
        const auto count = jack_midi_get_event_count(buffer);
        const auto frame = jack_last_frame_time(self.out_);
        const auto generation = self.session.load(std::memory_order_acquire);
        for (unsigned i = 0; i < count; ++i) {
            jack_midi_event_t event;
            if (jack_midi_event_get(&event, buffer, i) || !event.size ||
                event.size != ble_midi::channel_size(event.buffer[0]))
                continue;
            ble_midi::Message message;
            std::copy_n(event.buffer, event.size, message.data.begin());
            message.size = event.size;
            message.time = jack_frames_to_time(self.out_, frame + event.time);
            if (!self.outgoing.push({message, generation})) {
                self.overflow = true;
                break;
            }
        }
        return 0;
    }

    jack_client_t* in_{};
    jack_client_t* out_{};
    jack_port_t* input_{};
    jack_port_t* output_{};
    jack_port_t* engine_in_{};
    jack_port_t* engine_out_{};
    unsigned input_session_{1};
    bool sending_{};
};

GVariant* property(const char* path, const char* name) {
    if (!std::strcmp(name, "UUID"))
        return g_variant_new_string(!std::strcmp(path, ServicePath) ? ble_midi::Service
                                                                   : ble_midi::Characteristic);
    if (!std::strcmp(name, "Primary"))
        return g_variant_new_boolean(true);
    if (!std::strcmp(name, "Service"))
        return g_variant_new_object_path(ServicePath);
    if (!std::strcmp(name, "Flags")) {
        // BLE MIDI clients such as macOS CoreMIDI subscribe without bonding.
        // Encryption requirements here make those clients fail with
        // "Encryption is insufficient" before they ever reach AcquireNotify.
        const char* flags[]{"read", "write-without-response", "write", "notify", nullptr};
        return g_variant_new_strv(flags, -1);
    }
    if (!std::strcmp(name, "Type"))
        return g_variant_new_string("peripheral");
    if (!std::strcmp(name, "Discoverable"))
        return g_variant_new_boolean(!std::strcmp(path, DiscoveryPath));
    if (!std::strcmp(name, "LocalName"))
        return g_variant_new_string("PianoBox MIDI");
    if (!std::strcmp(name, "ServiceUUIDs")) {
        const char* uuids[]{ble_midi::Service, nullptr};
        return g_variant_new_strv(uuids, -1);
    }
    return nullptr;
}

GVariant* interface_properties(const char* path, GDBusInterfaceInfo* info) {
    GVariantBuilder properties;
    g_variant_builder_init(&properties, G_VARIANT_TYPE_VARDICT);
    for (auto** item = info->properties; *item; ++item) {
        auto* value = property(path, (*item)->name);
        g_variant_builder_add(&properties, "{sv}", (*item)->name,
                              value ? value : g_variant_new_boolean(false));
    }
    return g_variant_builder_end(&properties);
}

bool proxy_bool(GDBusProxy* proxy, const char* key) {
    g_autoptr(GVariant) value = proxy ? g_dbus_proxy_get_cached_property(proxy, key) : nullptr;
    return value && g_variant_get_boolean(value);
}

class Bridge {
public:
    explicit Bridge(const char* status) : status_(status) {}

    int run() {
        g_autoptr(GError) error = nullptr;
        g_autoptr(GDBusConnection) bus = g_bus_get_sync(G_BUS_TYPE_SYSTEM, nullptr, &error);
        if (!bus)
            throw std::runtime_error(error->message);
        bus_ = bus;
        g_autoptr(GDBusObjectManager) objects = g_dbus_object_manager_client_new_sync(
            bus_, G_DBUS_OBJECT_MANAGER_CLIENT_FLAGS_DO_NOT_AUTO_START, Bluez, "/",
            nullptr, nullptr, nullptr, nullptr, &error);
        if (!objects)
            throw std::runtime_error(error->message);
        objects_ = objects;
        g_autoptr(GDBusNodeInfo) exported = g_dbus_node_info_new_for_xml(ObjectsXml, nullptr);
        g_autoptr(GDBusNodeInfo) discovery = g_dbus_node_info_new_for_xml(DiscoveryXml, nullptr);
        g_autoptr(GDBusNodeInfo) reconnect = g_dbus_node_info_new_for_xml(ReconnectXml, nullptr);
        service_info_ = exported->interfaces[1];
        characteristic_info_ = exported->interfaces[2];
        export_object(Root, exported->interfaces[0]);
        export_object(ServicePath, service_info_);
        export_object(CharacteristicPath, characteristic_info_);
        export_object(DiscoveryPath, discovery->interfaces[0]);
        export_object(ReconnectPath, reconnect->interfaces[0]);
        g_autoptr(GMainLoop) loop = g_main_loop_new(nullptr, false);
        loop_ = loop;
        auto stop = [](void* data) -> gboolean {
            g_main_loop_quit(static_cast<Bridge*>(data)->loop_);
            return G_SOURCE_CONTINUE;
        };
        const auto term = g_unix_signal_add(SIGTERM, stop, this);
        const auto interrupt = g_unix_signal_add(SIGINT, stop, this);
        schedule_tick();
        g_main_loop_run(loop);
        if (tick_)
            g_source_remove(tick_);
        g_source_remove(term);
        g_source_remove(interrupt);
        close_peer();
        return midi_.down ? 1 : 0;
    }

private:
    void export_object(const char* path, GDBusInterfaceInfo* info) {
        static const GDBusInterfaceVTable handlers{method_call, get_property, nullptr, {}};
        g_autoptr(GError) error = nullptr;
        if (!g_dbus_connection_register_object(bus_, path, info, &handlers, this, nullptr, &error))
            throw std::runtime_error(error->message);
    }

    static GVariant* get_property(GDBusConnection*, const char*, const char* path, const char*,
                                  const char* name, GError**, void* data) {
        auto& self = *static_cast<Bridge*>(data);
        if (!std::strcmp(name, "WriteAcquired"))
            return g_variant_new_boolean(self.write_fd_ >= 0);
        if (!std::strcmp(name, "NotifyAcquired"))
            return g_variant_new_boolean(self.notify_fd_ >= 0);
        return property(path, name);
    }

    GVariant* managed_objects() {
        GVariantBuilder objects;
        g_variant_builder_init(&objects, G_VARIANT_TYPE("a{oa{sa{sv}}}"));
        for (const auto& item : {std::pair{ServicePath, service_info_},
                                 std::pair{CharacteristicPath, characteristic_info_}}) {
            GVariantBuilder interfaces;
            g_variant_builder_init(&interfaces, G_VARIANT_TYPE("a{sa{sv}}"));
            g_variant_builder_add(&interfaces, "{s@a{sv}}", item.second->name,
                                  interface_properties(item.first, item.second));
            g_variant_builder_add(&objects, "{o@a{sa{sv}}}", item.first,
                                  g_variant_builder_end(&interfaces));
        }
        return g_variant_new("(@a{oa{sa{sv}}})", g_variant_builder_end(&objects));
    }

    static void method_call(GDBusConnection*, const char* sender, const char* path, const char*,
                            const char* method, GVariant* parameters, GDBusMethodInvocation* reply,
                            void* data) {
        auto& self = *static_cast<Bridge*>(data);
        if (!std::strcmp(method, "GetManagedObjects")) {
            g_dbus_method_invocation_return_value(reply, self.managed_objects());
            return;
        }
        g_autofree char* owner = g_dbus_object_manager_client_get_name_owner(
            G_DBUS_OBJECT_MANAGER_CLIENT(self.objects_));
        if (!owner || std::strcmp(sender, owner)) {
            g_dbus_method_invocation_return_dbus_error(reply, "org.bluez.Error.NotAuthorized",
                                                       "This method is reserved for BlueZ.");
            return;
        }
        if (!std::strcmp(method, "Release")) {
            if (self.advertisement_ == path)
                self.advertisement_.clear();
            g_dbus_method_invocation_return_value(reply, nullptr);
        } else if (!std::strcmp(method, "ReadValue")) {
            auto* empty = g_variant_new_fixed_array(G_VARIANT_TYPE_BYTE, nullptr, 0, 1);
            g_dbus_method_invocation_return_value(reply, g_variant_new("(@ay)", empty));
        } else {
            g_autoptr(GVariant) options = nullptr;
            g_variant_get(parameters, "(@a{sv})", &options);
            self.acquire(!std::strcmp(method, "AcquireWrite"), options, reply);
        }
    }

    void acquire(bool write, GVariant* options, GDBusMethodInvocation* reply) {
        const char* path = nullptr;
        const char* link = nullptr;
        guint16 mtu = 23;
        g_variant_lookup(options, "device", "&o", &path);
        g_variant_lookup(options, "link", "&s", &link);
        g_variant_lookup(options, "mtu", "q", &mtu);
        g_autoptr(GDBusInterface) device = path ?
            g_dbus_object_manager_get_interface(objects_, path, Device) : nullptr;
        auto* proxy = device ? G_DBUS_PROXY(device) : nullptr;
        g_autoptr(GVariant) address = proxy ? g_dbus_proxy_get_cached_property(proxy, "Address") : nullptr;
        auto& fd = write ? write_fd_ : notify_fd_;
        // CoreMIDI and similar BLE MIDI clients use an unbonded LE link, so a
        // pairing check here would reject macOS before it can subscribe.
        if (!address || (link && std::strcmp(link, "LE")) ||
            proxy_bool(proxy, "Blocked") || (!peer_.empty() && peer_ != path) || fd >= 0) {
            g_dbus_method_invocation_return_dbus_error(reply, "org.bluez.Error.Failed",
                                                       "A Bluetooth MIDI connection is required.");
            return;
        }
        int sockets[2];
        if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0, sockets)) {
            g_dbus_method_invocation_return_dbus_error(reply, "org.bluez.Error.Failed",
                                                       "Could not open the MIDI data sockets.");
            return;
        }
        g_autoptr(GUnixFDList) descriptors = g_unix_fd_list_new_from_array(sockets + 1, 1);
        peer_ = path;
        address_ = g_variant_get_string(address, nullptr);
        fd = sockets[0];
        if (!write)
            payload_size_ = std::clamp<unsigned>(mtu, 23, 515) - 3;
        schedule_tick();
        g_dbus_method_invocation_return_value_with_unix_fd_list(
            reply, g_variant_new("(hq)", 0, mtu), descriptors);
    }

    void close_peer() {
        if (peer_.empty())
            return;
        if (write_fd_ >= 0)
            close(write_fd_);
        if (notify_fd_ >= 0)
            close(notify_fd_);
        write_fd_ = notify_fd_ = -1;
        peer_.clear();
        address_.clear();
        decoder_ = {};
        last_incoming_ = 0;
        midi_.end_session();
    }

    void update_adapter() {
        g_autofree char* owner = g_dbus_object_manager_client_get_name_owner(
            G_DBUS_OBJECT_MANAGER_CLIENT(objects_));
        std::string adapter;
        GList* objects = g_dbus_object_manager_get_objects(objects_);
        for (auto* item = objects; item; item = item->next) {
            auto* object = G_DBUS_OBJECT(item->data);
            g_autoptr(GDBusInterface) candidate = g_dbus_object_get_interface(object, Adapter);
            const char* path = g_dbus_object_get_object_path(object);
            if (candidate && (adapter.empty() || adapter > path))
                adapter = path;
        }
        g_list_free_full(objects, g_object_unref);
        if (adapter != adapter_ || owner_ != (owner ? owner : "")) {
            adapter_ = adapter;
            owner_ = owner ? owner : "";
            registered_ = false;
            advertisement_.clear();
            close_peer();
        }
        g_autoptr(GDBusInterface) settings = g_dbus_object_manager_get_interface(
            objects_, adapter_.empty() ? "/" : adapter_.c_str(), Adapter);
        g_autoptr(GDBusInterface) gatt = g_dbus_object_manager_get_interface(
            objects_, adapter_.empty() ? "/" : adapter_.c_str(), Gatt);
        g_autoptr(GDBusInterface) advertising = g_dbus_object_manager_get_interface(
            objects_, adapter_.empty() ? "/" : adapter_.c_str(), Advertising);
        if (!settings || !gatt || !advertising || !proxy_bool(G_DBUS_PROXY(settings), "Powered")) {
            close_peer();
            publish(false, !settings ? "No Bluetooth adapter is available."
                : !gatt || !advertising ? "The Bluetooth adapter does not support BLE MIDI."
                : "");
            return;
        }
        if (pending_ || g_get_monotonic_time() < retry_after_)
            return;
        if (!registered_) {
            change_registration(Gatt, "RegisterApplication", Root);
        } else {
            const std::string wanted = proxy_bool(G_DBUS_PROXY(settings), "Pairable")
                ? DiscoveryPath : ReconnectPath;
            if (!advertisement_.empty() && advertisement_ != wanted)
                change_registration(Advertising, "UnregisterAdvertisement", advertisement_.c_str());
            else if (advertisement_.empty())
                change_registration(Advertising, "RegisterAdvertisement", wanted.c_str());
            else
                publish(true, "");
        }
    }

    void change_registration(const char* interface, const char* method, const char* path) {
        pending_ = true;
        const bool remove = !std::strcmp(method, "UnregisterAdvertisement");
        GVariantBuilder options;
        g_variant_builder_init(&options, G_VARIANT_TYPE_VARDICT);
        auto* args = remove ? g_variant_new("(o)", path)
                            : g_variant_new("(oa{sv})", path, &options);
        auto* call = new Registration{this, adapter_, owner_, path, remove};
        g_dbus_connection_call(bus_, Bluez, adapter_.c_str(), interface, method, args, nullptr,
                               G_DBUS_CALL_FLAGS_NONE, 2500, nullptr, registration_done, call);
    }

    struct Registration {
        Bridge* bridge;
        std::string adapter, owner, path;
        bool remove;
    };

    static void registration_done(GObject* bus, GAsyncResult* result, void* data) {
        auto* call = static_cast<Registration*>(data);
        auto& self = *call->bridge;
        self.pending_ = false;
        g_autoptr(GError) error = nullptr;
        g_autoptr(GVariant) reply = g_dbus_connection_call_finish(G_DBUS_CONNECTION(bus), result, &error);
        g_autofree char* remote = error ? g_dbus_error_get_remote_error(error) : nullptr;
        if (self.adapter_ == call->adapter && self.owner_ == call->owner) {
            if (reply || (remote && !std::strcmp(remote, call->remove ? "org.bluez.Error.DoesNotExist"
                                                                      : "org.bluez.Error.AlreadyExists"))) {
                if (call->path == Root)
                    self.registered_ = true;
                else
                    self.advertisement_ = call->remove ? "" : call->path;
            } else {
                self.retry_after_ = g_get_monotonic_time() + 2000000;
                self.publish(false, "Bluetooth MIDI registration failed. Retrying.");
                g_printerr("Bluetooth MIDI registration: %s\n", error->message);
            }
        }
        delete call;
    }

    void receive() {
        if (write_fd_ < 0)
            return;
        std::array<std::uint8_t, ble_midi::MaxPacket> bytes;
        // Leave room for outbound notifications even when the peer is sending continuously.
        for (unsigned packet = 0; packet < 32; ++packet) {
            const auto size = recv(write_fd_, bytes.data(), bytes.size(), MSG_TRUNC);
            if (size < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
                return;
            if (size <= 0) {
                close_peer();
                return;
            }
            const auto arrival = jack_get_time();
            decoder_.decode(bytes.data(), size, [&](auto message) {
                message.time = std::max(last_incoming_, arrival + std::min<std::uint64_t>(message.time, 127) * 1000);
                last_incoming_ = message.time;
                if (!midi_.incoming.push({message, midi_.session}))
                    midi_.overflow = true;
            });
        }
    }

    void send_pending() {
        ble_midi::Packet packet;
        QueuedMessage queued;
        while (midi_.outgoing.peek(queued)) {
            midi_.outgoing.pop();
            if (notify_fd_ < 0 || queued.session != midi_.session)
                continue;
            if (!packet.append(queued.message, payload_size_)) {
                if (!send_packet(packet))
                    return;
                packet.size = 0;
                packet.append(queued.message, payload_size_);
            }
        }
        if (packet.size)
            send_packet(packet);
    }

    bool send_packet(const ble_midi::Packet& packet) {
        if (send(notify_fd_, packet.bytes.data(), packet.size, MSG_NOSIGNAL) == ssize_t(packet.size))
            return true;
        close_peer();
        return false;
    }

    void recover_stream() {
        midi_.reset_stream();
        decoder_ = {};
        last_incoming_ = 0;
        if (notify_fd_ < 0)
            return;
        const auto now = jack_get_time();
        for (unsigned channel = 0; channel < 16; ++channel) {
            ble_midi::Packet packet;
            for (const std::uint8_t control : {64, 66, 67, 123})
                packet.append({{static_cast<std::uint8_t>(0xb0 | channel), control, 0}, 3, now}, payload_size_);
            if (!send_packet(packet))
                return;
        }
    }

    bool active() const { return write_fd_ >= 0 || notify_fd_ >= 0; }

    bool schedule_tick() {
        const bool fast = active();
        if (tick_ && fast == fast_tick_)
            return false;
        if (tick_)
            g_source_remove(tick_);
        fast_tick_ = fast;
        tick_ = g_timeout_add(fast ? ConnectedTickMilliseconds : IdleTickMilliseconds,
                              tick_callback, this);
        return tick_ != 0;
    }

    static gboolean tick_callback(void* data) {
        auto& self = *static_cast<Bridge*>(data);
        self.tick();
        // A changed connection state replaces this source with a new interval.
        return self.schedule_tick() ? G_SOURCE_REMOVE : G_SOURCE_CONTINUE;
    }

    void tick() {
        if (midi_.down) {
            g_main_loop_quit(loop_);
            return;
        }
        if (midi_.overflow.exchange(false))
            recover_stream();
        // HUP on the LE sockets is independent of any A2DP connection to the same device.
        if (notify_fd_ >= 0) {
            char unused;
            if (recv(notify_fd_, &unused, sizeof(unused), MSG_PEEK) == 0)
                close_peer();
        }
        midi_.route(write_fd_ >= 0, notify_fd_ >= 0);
        receive();
        send_pending();
        const auto now = g_get_monotonic_time();
        if (now >= next_update_) {
            const gint64 interval = registered_ && !advertisement_.empty()
                ? 5 * AdapterRefreshMicroseconds : AdapterRefreshMicroseconds;
            next_update_ = now + interval;
            update_adapter();
        }
    }

    void publish(bool available, const char* message) {
        auto* object = json_object_new_object();
        json_object_object_add(object, "available", json_object_new_boolean(available));
        json_object_object_add(object, "pairing", json_object_new_boolean(advertisement_ == DiscoveryPath));
        json_object_object_add(object, "device", json_object_new_string(address_.c_str()));
        json_object_object_add(object, "sending", json_object_new_boolean(midi_.sending()));
        json_object_object_add(object, "message", json_object_new_string(message));
        const std::string contents = json_object_to_json_string_ext(object, JSON_C_TO_STRING_PLAIN);
        json_object_put(object);
        if (contents == last_status_)
            return;
        const auto temporary = status_ + ".tmp";
        if (auto* file = std::fopen(temporary.c_str(), "w")) {
            const auto written = std::fwrite(contents.data(), 1, contents.size(), file);
            if (!std::fclose(file) && written == contents.size() &&
                !std::rename(temporary.c_str(), status_.c_str()))
                last_status_ = contents;
        }
    }

    JackMidi midi_;
    ble_midi::Decoder decoder_;
    GDBusConnection* bus_{};
    GDBusObjectManager* objects_{};
    GDBusInterfaceInfo* service_info_{};
    GDBusInterfaceInfo* characteristic_info_{};
    GMainLoop* loop_{};
    std::string status_, last_status_, owner_, adapter_, advertisement_, peer_, address_;
    gint64 next_update_{}, retry_after_{};
    std::uint64_t last_incoming_{};
    int write_fd_{-1}, notify_fd_{-1};
    unsigned payload_size_{20};
    guint tick_{};
    bool registered_{}, pending_{}, fast_tick_{};
};
}

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr, "Usage: pianobox-midi-bridge STATUS_PATH\n");
        return 2;
    }
    try {
        return Bridge(argv[1]).run();
    } catch (const std::exception& error) {
        std::fprintf(stderr, "%s\n", error.what());
        return 1;
    }
}
