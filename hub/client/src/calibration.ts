export type Color = 'white' | 'black'
export type Point = [number, number]
export const pointLabels = ['Soft (pp)', 'Medium (mf)', 'Hard (ff)'] as const

/** Rounded mean of captured velocities, or undefined before any notes. */
export function velocityAverage(values: readonly number[]) {
  if (!values.length) return undefined
  return Math.round(values.reduce((total, value) => total + value, 0) / values.length)
}

const LOW = 1
const HIGH = 127

function slopes(xs: number[], ys: number[]): number[] {
  const count = xs.length
  const intervals = Array.from({ length: count - 1 }, (_, index) => xs[index + 1] - xs[index])
  const deltas = intervals.map((width, index) => (ys[index + 1] - ys[index]) / width)
  if (count === 2) return [deltas[0], deltas[0]]
  const result = Array<number>(count).fill(0)
  result[0] = edgeSlope(intervals[0], intervals[1], deltas[0], deltas[1])
  const last = count - 2
  result[count - 1] = edgeSlope(
    intervals[last], intervals[last - 1], deltas[last], deltas[last - 1])
  for (let index = 1; index < count - 1; index++) {
    if (deltas[index - 1] === 0 || deltas[index] === 0) {
      result[index] = 0
    } else {
      const first = 2 * intervals[index] + intervals[index - 1]
      const second = intervals[index] + 2 * intervals[index - 1]
      result[index] = (first + second) /
        (first / deltas[index - 1] + second / deltas[index])
    }
  }
  return result
}

function edgeSlope(first: number, second: number, firstDelta: number, secondDelta: number) {
  const slope = ((2 * first + second) * firstDelta - first * secondDelta) / (first + second)
  return Math.max(0, slope)
}

function evaluate(xs: number[], ys: number[], values: number[], input: number) {
  if (input <= xs[0]) return ys[0]
  if (input >= xs[xs.length - 1]) return ys[ys.length - 1]
  let index = 0
  while (index + 1 < xs.length && xs[index + 1] <= input) index++
  const width = xs[index + 1] - xs[index]
  const position = (input - xs[index]) / width
  const squared = position * position
  const cubed = squared * position
  return ((2 * cubed - 3 * squared + 1) * ys[index]
    + (cubed - 2 * squared + position) * width * values[index]
    + (-2 * cubed + 3 * squared) * ys[index + 1]
    + (cubed - squared) * width * values[index + 1])
}

function prepared(points: Point[]) {
  const full: Point[] = [[LOW, LOW], ...points, [HIGH, HIGH]]
  const xs = full.map(point => point[0])
  const ys = full.map(point => point[1])
  return { xs, ys, values: slopes(xs, ys) }
}

/** The 128-entry output table the engine uses for three fixed-input points. */
export function curveTable(points: Point[]) {
  const { xs, ys, values } = prepared(points)
  return Array.from({ length: 128 }, (_, input) => {
    const output = evaluate(xs, ys, values, input)
    return Math.max(LOW, Math.min(HIGH, Math.round(output)))
  })
}

/** A smooth SVG polyline through the same curve, without display rounding. */
export function curvePoints(points: Point[]) {
  const { xs, ys, values } = prepared(points)
  const steps = 504
  const result = []
  for (let index = 0; index <= steps; index++) {
    const input = LOW + (HIGH - LOW) * index / steps
    const output = Math.max(LOW, Math.min(HIGH, evaluate(xs, ys, values, input)))
    result.push(`${input},${128 - output}`)
  }
  return result.join(' ')
}

/** Keep a dragged output between the fixed endpoints and its neighbours. */
export function clampOutput(points: Point[], index: number, value: number) {
  const lower = index === 0 ? LOW : points[index - 1][1]
  const upper = index === points.length - 1 ? HIGH : points[index + 1][1]
  return Math.max(lower, Math.min(upper, Math.round(value)))
}

export function movePoint(points: Point[], index: number, value: number) {
  return points.map((point, current) => current === index
    ? [point[0], clampOutput(points, index, value)] as Point
    : point)
}
