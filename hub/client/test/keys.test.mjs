import assert from 'node:assert/strict'
import { test } from 'node:test'
import { pianoKeys } from '../src/format.ts'
import { layoutKeyboard } from '../src/keys.ts'

const { whiteKeys, blackKeys } = layoutKeyboard(pianoKeys)

const WHITE_WIDTH = 10
const BLACK_WIDTH = WHITE_WIDTH * (15 / 23.5)
const SHIFT = WHITE_WIDTH * (3 / 23.5)
const near = (actual, expected) => {
  assert.ok(Math.abs(actual - expected) < 1e-9, `${actual} != ${expected}`)
}

test('the keyboard has 52 white keys and 36 black keys', () => {
  assert.equal(whiteKeys.length, 52)
  assert.equal(blackKeys.length, 36)
  assert.equal(whiteKeys.length + blackKeys.length, pianoKeys.length)
  whiteKeys.forEach((key, index) => {
    near(key.x, index * WHITE_WIDTH)
    near(key.width, WHITE_WIDTH)
  })
  const last = whiteKeys.at(-1)
  near(last.x + last.width, 520)
})

test('black keys are offset from the white key seams', () => {
  const shapes = new Map([...whiteKeys, ...blackKeys].map(key => [key.key, key]))
  let edge = 0
  for (const key of pianoKeys) {
    const shape = shapes.get(key)
    const pitch = key % 12
    if (pitch === 1 || pitch === 3 || pitch === 6 || pitch === 8 || pitch === 10) {
      near(shape.width, BLACK_WIDTH)
      const expected = pitch === 1 || pitch === 6 ? edge - SHIFT
        : pitch === 3 || pitch === 10 ? edge + SHIFT : edge
      near(shape.x + shape.width / 2, expected)
    } else {
      near(shape.x, edge)
      edge += WHITE_WIDTH
    }
  }
})

test('the side groups spread apart to leave more white key surface', () => {
  const byKey = new Map(blackKeys.map(key => [key.key, key]))
  const cSharp = byKey.get(61)
  const dSharp = byKey.get(63)
  const pairGap = dSharp.x - (cSharp.x + cSharp.width)
  near(pairGap, WHITE_WIDTH + 2 * SHIFT - BLACK_WIDTH)
  assert.ok(pairGap > WHITE_WIDTH - BLACK_WIDTH)

  const fSharp = byKey.get(66)
  const gSharp = byKey.get(68)
  const aSharp = byKey.get(70)
  const firstGap = gSharp.x - (fSharp.x + fSharp.width)
  const secondGap = aSharp.x - (gSharp.x + gSharp.width)
  near(firstGap, secondGap)
  near(firstGap, WHITE_WIDTH - BLACK_WIDTH + SHIFT)
})
