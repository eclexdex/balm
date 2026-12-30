/* Observe actual ESM loaded bytes; never substitute or transform source. */
import { appendFileSync } from 'node:fs';
import { createHash } from 'node:crypto';

export async function load(url, context, nextLoad) {
  const result = await nextLoad(url, context);
  if (url.startsWith('file:') && result.source != null && process.env.ADVOCACY_JS_IMPORTS) {
    const sha256 = createHash('sha256').update(result.source).digest('hex');
    appendFileSync(process.env.ADVOCACY_JS_IMPORTS, JSON.stringify({ url, sha256, format: result.format }) + '\n');
  }
  return result;
}
