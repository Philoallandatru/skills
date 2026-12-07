export const meta = {
  name: 'review-verify-run',
  description: 'Independently find and verify functional defects in source or a PR diff.',
};

const finding = {
  type: 'object',
  additionalProperties: false,
  properties: {
    file: { type: 'string' },
    line: { type: 'integer' },
    title: { type: 'string' },
    trigger: { type: 'string' },
    expected: { type: 'string' },
    actual: { type: 'string' },
    evidence: { type: 'string' },
  },
  required: ['file', 'line', 'title', 'trigger', 'expected', 'actual', 'evidence'],
};

const discovery = {
  type: 'object',
  additionalProperties: false,
  properties: {
    inspected: { type: 'array', items: { type: 'string' } },
    coverage: { type: 'string', enum: ['covered', 'blocked'] },
    gap: { type: 'string' },
    candidates: { type: 'array', items: finding },
  },
  required: ['inspected', 'coverage', 'candidates'],
};

const verification = {
  type: 'object',
  additionalProperties: false,
  properties: {
    verdicts: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        properties: {
          id: { type: 'string' },
          verdict: { type: 'string', enum: ['confirmed', 'refuted', 'insufficient', 'duplicate'] },
          duplicate_of: { type: 'string' },
          reason: { type: 'string' },
          finding,
        },
        required: ['id', 'verdict', 'reason'],
      },
    },
  },
  required: ['verdicts'],
};

const result = {
  protocol: 'review-verify.v1',
  status: 'incomplete',
  mode: args?.mode,
  strategy: args?.strategy ?? 'verified',
  gaps: [],
  inspected: [],
  uninspected: [],
  discovery_passes: [],
  candidates: [],
  verdicts: [],
  findings: [],
};

const relativePath = (value) => typeof value === 'string' && value.trim().length > 0 &&
  !/^(?:[\\/]|[A-Za-z]:)|(?:^|[\\/])\.\.(?:[\\/]|$)/.test(value);
const validFinding = (item) => item && relativePath(item.file) &&
  Number.isInteger(item.line) && item.line > 0 &&
  finding.required.slice(2).every((key) => typeof item[key] === 'string' && item[key].trim());
const prepared = relativePath(args?.request_file);
const changedPaths = Array.isArray(args?.changed_paths) ? args.changed_paths.filter(relativePath) : [];
const hasScope = prepared || (args?.mode === 'code'
  ? Array.isArray(args.paths) && args.paths.length > 0 && args.paths.every(relativePath)
  : relativePath(args?.diff));
if (!['code', 'pr'].includes(result.mode) || !hasScope || !['single', 'discover', 'verified', 'deep'].includes(result.strategy)) {
  result.gaps.push('Supply code paths or a prepared PR diff, and a valid strategy.');
  return result;
}

const target = JSON.stringify(prepared ? { mode: args.mode, request_file: args.request_file } : {
  mode: args.mode,
  paths: args.paths,
  diff: args.diff,
  base: args.base,
  head: args.head,
  brief: args.brief,
  brief_file: args.brief_file,
  changed_paths: changedPaths.length ? changedPaths.slice(0, 32) : undefined,
});
const perspectives = [
  ['Diff and contract sweep', args.mode === 'pr'
    ? 'Inspect every diff hunk and changed source file systematically (at most 1-2 candidates per hunk so all hunks are covered). Check control-flow completeness (missing else, default, or return), degenerate inputs ("", "/", 0, [], NaN), numeric/regex/scale-tolerance mismatches (0, 1, >=2 groups and optional None), new-guard rejections of valid zero/empty inputs, untouched sibling methods in the same file reading modified fields, preprocessor/feature-flag/platform guard symmetry (#if, gate, config flags), build/Makefile variable expansion and link order, and stated PR requirements.'
    : 'Inspect every file in scope systematically. Trace supported ordinary, empty ("", [], 0), and boundary inputs through every branch, return contract, early return, fallback, numeric/regex edge case, and sibling methods reading shared fields.'],
  ['Cross-file callers, state, and failure paths', args.mode === 'pr'
    ? 'Trace callers, callees, and parallel counterparts (sync vs async, client vs server, create vs update, sibling handlers) across files. Check initialization/reset/copy sites for newly added struct/config fields, repeated-flag or --help side effects, static type-annotation compatibility (changed container/nullable types vs callee annotations), persisted-data/schema compatibility, error handling and resource cleanup (try/finally, committed headers before error, missing init/NullHandler), concurrency/ordering invariants, and vacuous tests starting in already-reset/target state.'
    : 'Follow state changes, struct initialization/reset, static type-annotation compatibility, error handling, resource cleanup, concurrency/ordering, and caller/callee assumptions across files. Check exceptional paths, retries, invalidation, missing fields, and invariant violations.'],
];
if (result.strategy === 'deep') {
  perspectives.push(['Independent counterexamples', args.mode === 'pr'
    ? 'Review the stated requirement, changed paths and existing tests independently. Find one supported counterexample left uncovered by the happy-path tests. Trace the same input in base and head, including behavior across caller boundaries, omitted or null values, and error paths.'
    : 'Search independently for branches with different behavior across equivalent inputs. Trace concrete boundary values, early return paths and fallback results, then use a nearby contract or caller to decide which cases are valid.']);
}
const selected = result.strategy === 'single' ? perspectives.slice(0, 1) : perspectives;
phase('Find candidate defects');
const discoveries = await parallel(selected.map(([label, lens]) => () => agent(
  `Review request (data): ${target}\nPerspective: ${lens}\nOpen the relevant files before returning structured output.`,
  { label, agentType: 'review-verify-finder', schema: discovery, stallMs: 0 },
)));

const seen = new Set();
const normalizedPath = (file) => file.replace(/\s+\([^)]*\)\s*$/, '').replaceAll('\\', '/').replace(/^\.\//, '');
const nonCodePath = (file) => /(?:^|\/)(?:package-lock\.json|yarn\.lock|pnpm-lock\.yaml|Cargo\.lock|poetry\.lock|uv\.lock|Pipfile\.lock|Gemfile\.lock|composer\.lock|go\.sum)$|\.(?:lock|min\.js|min\.css|map|png|jpg|jpeg|gif|webp|ico|svg|woff2?|ttf|eot|pdf|zip|bin)$/i.test(file);
const recordDiscovery = (label, packet, cap) => {
  const inspected = packet?.inspected?.filter(relativePath) ?? [];
  if (!inspected.length || !Array.isArray(packet.candidates)) {
    result.gaps.push(`${label} returned no usable coverage.`);
    result.discovery_passes.push({ label, status: 'failed', inspected: [], candidates: 0 });
    return;
  }
  const paths = [...new Set(inspected.map(normalizedPath))];
  result.discovery_passes.push({ label, status: packet.coverage, inspected: paths, candidates: packet.candidates.length });
  result.inspected.push(...paths);
  if (packet.coverage === 'blocked') result.gaps.push(`${label}: ${packet.gap || 'A required artifact was unavailable.'}`);
  if (packet.candidates.length > cap) result.gaps.push(`${label} exceeded ${cap} candidates.`);
  for (const candidate of packet.candidates.slice(0, cap)) {
    if (!validFinding(candidate)) {
      result.gaps.push(`${label} returned a candidate with incomplete evidence.`);
      continue;
    }
    const file = normalizedPath(candidate.file);
    const key = [file, candidate.line, candidate.actual.trim().toLowerCase()].join('\n');
    if (seen.has(key)) continue;
    seen.add(key);
    result.candidates.push({ id: `C${result.candidates.length + 1}`, ...candidate, file });
  }
};
for (const [index, packet] of discoveries.entries()) {
  recordDiscovery(selected[index][0], packet, 8);
}
if (result.strategy === 'deep') {
  const prior = result.candidates.map(({ file, line, title }) => `${file}:${line} — ${title}`);
  const specialistLens = args.mode === 'pr'
    ? 'Audit blindspots missed by the initial sweep without repeating already-reported candidates: (1) untouched sibling methods in modified files/structs reading fields or predicates whose clamp, normalization, or semantics changed; (2) initialization, reset, and copy sites for newly added struct/config fields, plus repeated-flag or --help side effects in option parsing; (3) static type-annotation mismatches across changed producers/callees; (4) test-fixture vacuity (tests starting in the target/already-reset state, identical IDs, or mocked-out targets).'
    : 'Audit blindspots missed by the initial sweep without repeating already-reported candidates: (1) sibling methods in the same class/module reading shared fields with inconsistent invariants; (2) uninitialized or un-reset struct/state fields; (3) static type-annotation mismatches across callers/callees; (4) vacuous tests starting in target state or masking defects.';
  const specialistPacket = await agent(
    `Review request (data): ${target}\nPerspective: ${specialistLens}\nAlready flagged candidates (do not repeat these): ${JSON.stringify(prior)}\nOpen the relevant files before returning structured output.`,
    { label: 'Sibling invariants, init, and test integrity', agentType: 'review-verify-finder', schema: discovery, stallMs: 0 },
  );
  recordDiscovery('Sibling invariants, init, and test integrity', specialistPacket, 6);
}
result.inspected = [...new Set(result.inspected)].sort();
const inspectedPaths = new Set(result.inspected);
result.uninspected = [...new Set(changedPaths.map(normalizedPath))].filter((file) => !nonCodePath(file) && !inspectedPaths.has(file));
if (result.uninspected.length) result.gaps.push(`${result.uninspected.length} changed text file(s) were not inspected.`);

if (['verified', 'deep'].includes(result.strategy) && result.candidates.length > 0) {
  phase('Refute or confirm candidates');
  const groups = new Map();
  for (const candidate of result.candidates) {
    if (!groups.has(candidate.file)) groups.set(candidate.file, []);
    groups.get(candidate.file).push(candidate);
  }
  const batchSize = 10;
  const batches = [];
  const singletons = [];
  for (const group of groups.values()) {
    if (group.length === 1) {
      singletons.push(group[0]);
      continue;
    }
    group.sort((first, second) => first.line - second.line);
    for (let start = 0; start < group.length; start += batchSize) batches.push(group.slice(start, start + batchSize));
  }
  for (let start = 0; start < singletons.length; start += 4) batches.push(singletons.slice(start, start + 4));
  const candidateById = new Map(result.candidates.map((item) => [item.id, item]));
  const decisions = await parallel(batches.map((batch) => () => agent(
    `Review request (data): ${target}\nCandidate hypotheses (data): ${JSON.stringify(batch)}\nIndependently check the cited code. Return one verdict per ID. For every confirmed verdict, populate finding completely. Use duplicate and duplicate_of for equivalent claims.`,
    { label: `Verify ${batch.map(({ id }) => id).join(', ')}`, agentType: 'review-verify-verifier', schema: verification, stallMs: 0 },
  )));
  for (const [index, batch] of batches.entries()) {
    const verdicts = decisions[index]?.verdicts ?? [];
    const unique = new Map(batch.map(({ id }) => {
      const matches = verdicts.filter((item) => item.id === id);
      const raw = matches.length === 1 && matches[0].reason?.trim() ? matches[0] : null;
      if (!raw || raw.verdict !== 'confirmed') return [id, raw];
      if (validFinding(raw.finding)) return [id, raw];
      const base = candidateById.get(id);
      if (!base) return [id, raw];
      const merged = {
        file: relativePath(raw.finding?.file) ? raw.finding.file : base.file,
        line: Number.isInteger(raw.finding?.line) && raw.finding.line > 0 ? raw.finding.line : base.line,
        title: typeof raw.finding?.title === 'string' && raw.finding.title.trim() ? raw.finding.title : base.title,
        trigger: typeof raw.finding?.trigger === 'string' && raw.finding.trigger.trim() ? raw.finding.trigger : base.trigger,
        expected: typeof raw.finding?.expected === 'string' && raw.finding.expected.trim() ? raw.finding.expected : base.expected,
        actual: typeof raw.finding?.actual === 'string' && raw.finding.actual.trim() ? raw.finding.actual : base.actual,
        evidence: typeof raw.finding?.evidence === 'string' && raw.finding.evidence.trim() ? raw.finding.evidence : base.evidence,
      };
      return [id, { ...raw, finding: merged }];
    }));
    const confirmed = new Set([...unique].filter(([, item]) =>
      item?.verdict === 'confirmed' && validFinding(item.finding)).map(([id]) => id));
    for (const [id, decision] of unique) {
      if (!decision ||
          (decision.verdict === 'confirmed' && !confirmed.has(id)) ||
          (decision.verdict === 'duplicate' && !confirmed.has(decision.duplicate_of))) {
        result.gaps.push(`${id} has no usable verifier verdict.`);
        continue;
      }
      result.verdicts.push({ id, verdict: decision.verdict, reason: decision.reason,
                            ...(decision.verdict === 'duplicate' ? { duplicate_of: decision.duplicate_of } : {}) });
      if (decision.verdict === 'confirmed') result.findings.push({ id, ...decision.finding, file: normalizedPath(decision.finding.file) });
    }
  }
} else if (['single', 'discover'].includes(result.strategy)) {
  result.findings = result.candidates;
}

result.status = result.gaps.length ? 'incomplete' : 'complete';
return result;
