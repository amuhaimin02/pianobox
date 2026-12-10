const WHITE_WIDTH = 10
// Proportions from a measured acoustic piano: 23.5 mm white keys,
// 15 mm black keys, with the side groups shifted 3 mm off the seam.
const BLACK_WIDTH = WHITE_WIDTH * (15 / 23.5)
const BLACK_SHIFT = WHITE_WIDTH * (3 / 23.5)

const BLACK_PITCHES = new Set([1, 3, 6, 8, 10])
const LEFT_PITCHES = new Set([1, 6])
const RIGHT_PITCHES = new Set([3, 10])

export interface KeyShape {
  key: number
  x: number
  width: number
}

export interface KeyboardLayout {
  whiteKeys: KeyShape[]
  blackKeys: KeyShape[]
}

export function layoutKeyboard(keys: number[]): KeyboardLayout {
  const whiteKeys: KeyShape[] = []
  const blackKeys: KeyShape[] = []
  let whiteCount = 0

  for (const key of keys) {
    const pitch = key % 12
    if (BLACK_PITCHES.has(pitch)) {
      const edge = whiteCount * WHITE_WIDTH
      const shift = LEFT_PITCHES.has(pitch) ? -BLACK_SHIFT
        : RIGHT_PITCHES.has(pitch) ? BLACK_SHIFT : 0
      blackKeys.push({ key, x: edge - BLACK_WIDTH / 2 + shift, width: BLACK_WIDTH })
    } else {
      whiteKeys.push({ key, x: whiteCount * WHITE_WIDTH, width: WHITE_WIDTH })
      whiteCount++
    }
  }

  return { whiteKeys, blackKeys }
}
