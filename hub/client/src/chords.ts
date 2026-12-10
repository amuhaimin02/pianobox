type ChordReading =
  | { kind: 'idle' | 'unrecognized' }
  | { kind: 'chord'; primary: string; alternate?: string }

// Semitones and letter steps from the root, folded into one octave.
const degrees = {
  '♭9': [1, 1], '9': [2, 1], '♯9': [3, 1],
  '♭3': [3, 2], '3': [4, 2],
  '11': [5, 3], '♯11': [6, 3],
  '♭5': [6, 4], '5': [7, 4], '♯5': [8, 4],
  '♭13': [8, 5], '13': [9, 5],
  '𝄫7': [9, 6], '♭7': [10, 6], '7': [11, 6],
} as const
type Degree = keyof typeof degrees

const letters = 'CDEFGAB'
const naturalPitches = [0, 2, 4, 5, 7, 9, 11]
const roots = ['C', 'D♭', 'D', 'E♭', 'E', 'F', 'F♯', 'G', 'A♭', 'A', 'B♭', 'B']

function toneMask(tones: readonly Degree[]) {
  return tones.reduce((mask, tone) => mask | (1 << degrees[tone][0]), 1)
}

function pattern(suffix: string, required: readonly Degree[], optional: readonly Degree[] = []) {
  const tones = [...required, ...optional]
  return { suffix, tones, required: toneMask(required), allowed: toneMask(tones) }
}

const extensions = [
  { number: 7, required: [], optional: ['5'] },
  { number: 9, required: ['9'], optional: ['5'] },
  { number: 11, required: ['11'], optional: ['5', '9'] },
  { number: 13, required: ['13'], optional: ['5', '9', '11'] },
] as const

const seventhQualities = [
  { name: '', tones: ['3', '♭7'] },
  { name: 'maj', tones: ['3', '7'] },
  { name: 'm', tones: ['♭3', '♭7'] },
] as const

const dominantAlterations: readonly (readonly Degree[])[] = [
  ['♭5'], ['♯5'], ['♭9'], ['♯9'], ['♯11'], ['♭13'],
  ['♭5', '♭9'], ['♭5', '♯9'], ['♯5', '♭9'], ['♯5', '♯9'],
  ['♭9', '♯11'], ['♯9', '♯11'], ['♭9', '♭13'], ['♯9', '♭13'], ['♯11', '♭13'],
  ['♭9', '♯11', '♭13'], ['♯9', '♯11', '♭13'],
]

// Table order breaks ties after the bass and the number of omitted tones.
const patterns = [
  pattern('', ['3', '5']),
  pattern('m', ['♭3', '5']),
  pattern('dim', ['♭3', '♭5']),
  pattern('aug', ['3', '♯5']),
  pattern('sus2', ['9', '5']),
  pattern('sus4', ['11', '5']),
  pattern('6', ['3', '13'], ['5']),
  pattern('m6', ['♭3', '13'], ['5']),
  pattern('add9', ['3', '5', '9']),
  pattern('m(add9)', ['♭3', '5', '9']),
  pattern('6/9', ['3', '13', '9'], ['5']),
  pattern('m6/9', ['♭3', '13', '9'], ['5']),
  ...extensions.flatMap(({ number, required, optional }) => seventhQualities.map(({ name, tones }) =>
    pattern(name + number, [...tones, ...required], optional))),
  pattern('mMaj7', ['♭3', '7'], ['5']),
  pattern('m7(♭5)', ['♭3', '♭5', '♭7']),
  pattern('m9(♭5)', ['♭3', '♭5', '♭7', '9']),
  pattern('m11(♭5)', ['♭3', '♭5', '♭7', '11'], ['9']),
  pattern('dim7', ['♭3', '♭5', '𝄫7']),
  pattern('maj7(♯5)', ['3', '♯5', '7']),
  pattern('7sus4', ['11', '♭7'], ['5']),
  pattern('9sus4', ['11', '♭7', '9'], ['5']),
  pattern('13sus4', ['11', '♭7', '13'], ['5', '9']),
]

for (const { number, required, optional } of extensions) {
  for (const alterations of dominantAlterations) {
    const altersDegree = (tone: Degree) => alterations.some(alteration => degrees[alteration][1] === degrees[tone][1])
    if (required.some(altersDegree)) continue
    patterns.push(pattern(number + '(' + alterations.join(',') + ')',
      ['3', '♭7', ...required, ...alterations], optional.filter(tone => !altersDegree(tone))))
  }
}

function spellBass(bass: number, root: number, tones: readonly Degree[]) {
  const interval = (bass - root + 12) % 12
  const degree = tones.find(tone => degrees[tone][0] === interval)!
  const letter = (letters.indexOf(roots[root][0]) + degrees[degree][1]) % letters.length
  const accidental = (bass - naturalPitches[letter] + 18) % 12 - 6
  return letters[letter] + (accidental < 0 ? '♭'.repeat(-accidental) : '♯'.repeat(accidental))
}

export function identifyChord(keys: readonly number[]): ChordReading {
  const pitches = new Set(keys.map(key => key % 12))
  if (pitches.size < 3) return { kind: 'idle' }

  const bass = Math.min(...keys) % 12
  const matches = []
  for (const root of pitches) {
    let held = 0
    for (const pitch of pitches) held |= 1 << ((pitch - root + 12) % 12)

    for (const [order, chord] of patterns.entries()) {
      if ((held & chord.required) !== chord.required || (held & chord.allowed) !== held) continue
      matches.push({ root, order, chord, omitted: chord.tones.length + 1 - pitches.size })
    }
  }

  matches.sort((left, right) => Number(right.root === bass) - Number(left.root === bass)
    || left.omitted - right.omitted || left.order - right.order || left.root - right.root)

  const symbols = new Set<string>()
  for (const { root, chord } of matches) {
    const slash = root === bass ? '' : '/' + spellBass(bass, root, chord.tones)
    symbols.add(roots[root] + chord.suffix + slash)
    if (symbols.size === 2) break
  }
  const [primary, alternate] = symbols
  if (!primary) return { kind: 'unrecognized' }
  return alternate ? { kind: 'chord', primary, alternate } : { kind: 'chord', primary }
}
