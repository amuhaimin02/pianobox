import assert from 'node:assert/strict'
import { test } from 'node:test'
import { identifyChord } from '../src/chords.ts'

const cases = [
  ['C major', [60, 64, 67], 'C'],
  ['C minor', [60, 63, 67], 'Cm'],
  ['diminished triad', [60, 63, 66], 'Cdim'],
  ['augmented triad', [60, 64, 68], 'Caug'],
  ['suspended second', [60, 62, 67], 'Csus2', 'Gsus4/C'],
  ['suspended fourth', [60, 65, 67], 'Csus4', 'Fsus2/C'],
  ['inversion with unordered notes', [72, 52, 67], 'C/E'],
  ['theoretical spelling of a slash bass', [73, 58, 66], 'F♯/A♯'],
  ['octave doublings', [72, 60, 48, 64, 67, 76], 'C'],
  ['C in the bass of an ambiguous chord', [60, 64, 67, 69], 'C6', 'Am7/C'],
  ['A in the bass of the same pitch classes', [57, 60, 64, 67], 'Am7', 'C6/A'],
  ['add9', [60, 64, 67, 74], 'Cadd9'],
  ['6/9', [60, 64, 67, 69, 74], 'C6/9'],
  ['major seventh without a fifth', [60, 64, 71], 'Cmaj7'],
  ['minor seventh without a fifth', [60, 63, 70], 'Cm7'],
  ['half diminished', [60, 63, 66, 70], 'Cm7(♭5)'],
  ['diminished seventh', [60, 63, 66, 69], 'Cdim7'],
  ['dominant ninth', [60, 64, 70, 74], 'C9'],
  ['major ninth', [60, 64, 71, 74], 'Cmaj9'],
  ['minor eleventh with a fifth and a ninth', [60, 63, 67, 70, 74, 77], 'Cm11'],
  ['minor eleventh without a fifth or ninth', [60, 63, 70, 77], 'Cm11'],
  ['dominant eleventh', [60, 64, 70, 77], 'C11'],
  ['dominant thirteenth without a fifth, ninth, or eleventh', [60, 64, 70, 81], 'C13'],
  ['major thirteenth', [60, 64, 71, 81], 'Cmaj13'],
  ['minor thirteenth', [60, 63, 70, 81], 'Cm13'],
  ['altered ninth', [60, 64, 70, 73], 'C7(♭9)'],
  ['sharp eleventh with a natural fifth', [60, 64, 67, 70, 78, 81], 'C13(♯11)'],
  ['several simultaneous alterations', [60, 64, 67, 70, 73, 78, 80], 'C7(♭9,♯11,♭13)'],
  ['a complete altered fifth ranks ahead of an omitted fifth', [60, 64, 66, 70], 'C7(♭5)', 'C7(♯11)'],
]

for (const [description, keys, primary, alternate] of cases) {
  test(description, () => {
    const chord = identifyChord(keys)
    assert.equal(chord.kind, 'chord')
    assert.equal(chord.primary, primary)
    if (alternate) assert.equal(chord.alternate, alternate)
  })
}

test('empty input and fewer than three distinct pitches are idle', () => {
  for (const keys of [[], [60], [60, 64], [60, 72, 84], [60, 64, 72]]) {
    assert.deepEqual(identifyChord(keys), { kind: 'idle' })
  }
})

test('a match must account for every held pitch and use a held root', () => {
  for (const keys of [[60, 61, 62], [60, 64, 67, 71, 73], [64, 70, 74, 81]]) {
    assert.deepEqual(identifyChord(keys), { kind: 'unrecognized' })
  }
})
