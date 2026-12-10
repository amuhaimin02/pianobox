/** Decode the base64 amplitude envelope returned by the track peaks API. */
export function decodePeaks(encoded?: string): Uint8Array {
  if (!encoded) return new Uint8Array()
  try {
    const binary = atob(encoded)
    const values = new Uint8Array(binary.length)
    for (let index = 0; index < binary.length; index++) values[index] = binary.charCodeAt(index)
    return values
  } catch {
    return new Uint8Array()
  }
}
