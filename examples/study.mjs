/** Load only the 15 pinned public T1-weighted slices. No external file access. */
export const side = 204;
export const indices = Array.from({ length: 15 }, (_, i) => 144 + 3 * i);
export async function study(frames, decodePNG) {
  if (frames.length !== indices.length) throw Error('Incomplete MRI series');
  return Promise.all(
    frames.map(async (uri) => {
      if (!uri.startsWith('data:image/png;base64,')) throw Error('Expected embedded MRI');
      const bytes = Uint8Array.from(atob(uri.split(',')[1]), (c) => c.charCodeAt(0));
      const { width, height, channels, bitDepth, samples } = await decodePNG(bytes);
      if (width !== side || height !== side || channels !== 1 || bitDepth !== 16) {
        throw Error('Unexpected MRI pixel format');
      }
      return samples;
    }),
  );
}
