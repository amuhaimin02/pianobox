#include "../engine/velocity.hpp"

#include <cassert>

int main() {
    VelocityResponse response;
    for (unsigned velocity = 1; velocity <= 127; ++velocity) {
        response.white[velocity] = velocity;
        response.black[velocity] = (velocity + 1) / 2;
    }
    assert(response.note_on(21, 64) == 64);
    assert(response.note_on(22, 64) == 32);
    response.bass_treble = 100;
    assert(response.note_on(21, 64) == 56);
    assert(response.note_on(60, 64) == 64);
    assert(response.note_on(108, 64) == 72);
    assert(response.note_on(22, 64) == 26);
    assert(response.note_on(23, 10) == 8);
    assert(response.note_on(107, 118) == 120);
    assert(response.note_on(0, 64) == response.note_on(21, 64));
    assert(response.note_on(127, 64) == response.note_on(108, 64));

    response.black = response.white;
    for (int amount : {0, 50, 100}) {
        response.bass_treble = amount;
        for (unsigned key = 0; key < 128; ++key) {
            assert(response.note_on(key, 1) == 1);
            assert(response.note_on(key, 127) == 127);
            for (unsigned velocity = 2; velocity <= 127; ++velocity) {
                assert(response.note_on(key, velocity) >= response.note_on(key, velocity - 1));
                if (key > 0)
                    assert(response.note_on(key, velocity) >= response.note_on(key - 1, velocity));
            }
        }
    }
}
