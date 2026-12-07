// Apply the review profile to the pinned Qwen Code 0.22 runtime in memory.
// Keep its cancellation signals, permissions, and synchronous VM guard.
import { registerHooks } from 'node:module';

const expected = new URL(process.env.REVIEW_VERIFY_ENDPOINT);
const expectedModel = process.env.REVIEW_VERIFY_MODEL;

function replaceOnce(source, before, after) {
  const offset = source.indexOf(before);
  if (offset < 0 || source.indexOf(before, offset + before.length) !== -1) {
    throw new Error(`Unsupported Qwen Code runtime for local review (${before.slice(0, 80)}).`);
  }
  return source.slice(0, offset) + after + source.slice(offset + before.length);
}

function replaceBlock(source, start, end, replacement) {
  const left = source.indexOf(start);
  const right = source.indexOf(end, left + start.length);
  if (left < 0 || right < 0) throw new Error('Unsupported Qwen Code workflow deadline implementation.');
  return replaceOnce(source, source.slice(left, right + end.length), replacement);
}

const hostGuard = `    const expected = new URL(${JSON.stringify(expected.href)});
    const destination = new URL(url);
    const completion = expected.pathname.replace(/\\/$/, '') + '/chat/completions';
    const requested = JSON.parse(init?.body || '{}').model;
    if (destination.origin !== expected.origin || destination.pathname !== completion || requested !== ${JSON.stringify(expectedModel)}) {
      throw new Error('Review requests must use the configured local endpoint and model.');
    }
`;

registerHooks({
  load(url, context, nextLoad) {
    const loaded = nextLoad(url, context);
    if (!url.includes('/@qwen-code/qwen-code/chunks/')) return loaded;
    if (url.endsWith('/workflow-2FCMBTBZ.js')) {
      let source = loaded.source.toString();
      source = replaceBlock(source, '        const timeoutPromise = new Promise((_, reject) => {',
        '        return await Promise.race([result, timeoutPromise]);', '        return await result;');
      const bounded = 'max_turns: resolveSubagentMaxTurns(),';
      const deadline = 'max_time_minutes: resolveSubagentMaxTimeMinutes()';
      if (source.split(bounded).length !== 3 || source.split(deadline).length !== 3) {
        throw new Error('Unsupported Qwen Code subagent deadline implementation.');
      }
      source = source.replaceAll(bounded, 'max_turns: undefined,').replaceAll(deadline, 'max_time_minutes: undefined');
      return { ...loaded, source };
    }
    if (url.endsWith('/chunk-VSNPOSDN.js')) {
      let source = loaded.source.toString();
      source = replaceOnce(source, '  async fetchWithTimeout(url, init, ms, controller) {\n',
        '  async fetchWithTimeout(url, init, ms, controller) {\n' + hostGuard);
      source = replaceOnce(source, '    const timeout = setTimeout(() => controller.abort(), ms);',
        '    const timeout = ms > 0 && ms < 2147483647 ? setTimeout(() => controller.abort(), ms) : undefined;');
      source = replaceOnce(source, '    const fetchOptions = {\n      signal: controller.signal,',
        '    const fetchOptions = {\n      redirect: "error",\n      signal: controller.signal,');
      return { ...loaded, source };
    }
    return loaded;
  },
});
