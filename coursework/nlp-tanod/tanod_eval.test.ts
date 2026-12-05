/**
 * Runs Tanod's own answer() (dashboard/src/tanod/brain.ts, unchanged) on every
 * question in questions.json and on each preprocessed version of it from
 * results/variants.json, and writes results/predictions.json for analyze.py.
 * Also records, for each question:
 * - the keyword-overlap baseline;
 * - the first committed version of Tanod (versions/brain_v1.ts);
 * - an ablation of the current topic scorer, rebuilt here from brain.ts with
 *   its matching parts switched on one at a time.
 *
 * answer() is pure: it never calls the API, so no server is needed. Questions
 * that need live figures come back as a lookup, which is what is recorded.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import {
  allWrittenReplies,
  answer,
  distance,
  normalize,
  type Answer,
  type Context,
  type Reply,
} from '../../dashboard/src/tanod/brain';
import * as v1 from './versions/brain_v1';

const here = (p: string) => new URL(p, import.meta.url);

interface Question {
  id: string;
  category: string;
  question: string;
  expected: string;
  context?: Context;
}

const questions = JSON.parse(readFileSync(here('./questions.json'), 'utf8')) as Question[];
const variants = JSON.parse(readFileSync(here('./results/variants.json'), 'utf8')) as Record<
  string,
  Record<string, string>
>;

type Written = { id: string; reply: Reply }[];
const sameText = (a: string[], b: string[]) => JSON.stringify(a) === JSON.stringify(b);

/** Name what Tanod did with a question, in the same terms as `expected`. */
export function outcome(result: Answer, written: Written = allWrittenReplies()): string {
  if ('lookup' in result) return `lookup:${result.lookup.kind}`;
  const reply = result.reply;
  const exact = written.find((t) => sameText(t.reply.text, reply.text));
  if (exact) return exact.id;
  // Two topics answered one after the other (compound questions).
  const parts = written.filter((t) => {
    const joined = reply.text.join('\n');
    return t.reply.text.length > 0 && joined.includes(t.reply.text.join('\n'));
  });
  if (parts.length >= 2) {
    const ordered = parts
      .map((t) => ({ id: t.id, at: reply.text.indexOf(t.reply.text[0]) }))
      .sort((a, b) => a.at - b.at)
      .map((t) => t.id);
    return `both:${ordered.join('+')}`;
  }
  const first = reply.text[0] ?? '';
  if (first.startsWith('Pasensya')) return 'shrug';
  if (first.startsWith('Which list do you mean')) return 'ask_list';
  if (first.startsWith('Open a contract from the list first')) return 'ask_open';
  if (first.startsWith('That’s all I have')) return 'no_more';
  if (first.startsWith('Type a question')) return 'empty';
  if (reply.topic) return `more:${reply.topic}`;
  return `other:${reply.mood}`;
}

/* ---------------------------------------------------------------------------
 * Topic cue lists, read from the source so brain.ts need not export them.
 * ------------------------------------------------------------------------ */

const SRC = readFileSync(here('../../dashboard/src/tanod/brain.ts'), 'utf8');

interface TopicCues {
  id: string;
  cues: string[];
  words: Set<string>;
  fuzzyFrom: number;
}

function topicCues(): TopicCues[] {
  const body = SRC.slice(SRC.indexOf('const TOPICS: Topic[] = ['));
  const starts = [...body.matchAll(/\{\s*id: '([a-z_]+)',\s*cues: \[([\s\S]*?)\]/g)];
  return starts.map((m, i) => {
    const cues = [...m[2].matchAll(/'([^']*)'/g)].map((c) => c[1]);
    const block = body.slice(m.index, starts[i + 1]?.index ?? body.length);
    const fuzzy = /fuzzyFrom: (\d+)/.exec(block);
    return {
      id: m[1],
      cues,
      words: new Set(cues.flatMap((c) => c.split(' '))),
      fuzzyFrom: fuzzy ? Number(fuzzy[1]) : 6,
    };
  });
}

const TOPICS = topicCues();

/* ---------------------------------------------------------------------------
 * Baseline: the topic sharing the most exact words with the question, using
 * every word of every cue, with none of Tanod's phrase weighting, prefix or
 * misspelling matching, lookups, follow-ups or priority rules.
 * ------------------------------------------------------------------------ */

function baseline(question: string, ignore: Set<string> = new Set()): string {
  const words = normalize(question)
    .split(' ')
    .filter((w) => w && !ignore.has(w));
  let best = 'shrug';
  let bestScore = 0;
  for (const topic of TOPICS) {
    const s = words.filter((w) => topic.words.has(w)).length;
    if (s > bestScore) {
      best = topic.id;
      bestScore = s;
    }
  }
  return best;
}

/**
 * A stronger baseline: the same overlap count, but NLTK's English stop words
 * ("the", "what", "is" ...) are ignored, so a shared function word no longer
 * picks a topic. Same list as preprocess.py (results/stopwords.json).
 */
const STOPWORDS = new Set(
  JSON.parse(readFileSync(here('./results/stopwords.json'), 'utf8')) as string[],
);

/* ---------------------------------------------------------------------------
 * Ablation of the topic scorer. Rebuilt from score() and bestTopic() in
 * brain.ts, using its own normalize() and distance(), with each matching part
 * behind a switch. With every switch on it should pick what Tanod's scorer
 * picks; analyze.py reports how often it agrees with deployed Tanod.
 * ------------------------------------------------------------------------ */

interface Parts {
  phrases: boolean;
  prefix: boolean;
  misspellings: boolean;
}

const EXTRA_KNOWN = /known \?\?= new Set\(\[[\s\S]*?\.\.\.\[([^\]]*)\]/.exec(SRC)!;
const VOCABULARY = new Set([
  ...TOPICS.flatMap((t) => t.cues.flatMap((c) => c.split(' '))),
  ...[...EXTRA_KNOWN[1].matchAll(/'([^']*)'/g)].map((m) => m[1]),
]);

function misspelled(word: string, cue: string): boolean {
  if (word.length < 4) return false;
  const limit = cue.length >= 8 ? 2 : 1;
  return distance(word, cue, limit) <= limit;
}

function scoreTopic(q: string, words: Set<string>, topic: TopicCues, on: Parts): number {
  let total = 0;
  for (const cue of topic.cues) {
    if (cue.includes(' ')) {
      if (on.phrases && ` ${q} `.includes(` ${cue} `)) total += 2 + cue.split(' ').length;
    } else if (words.has(cue) || (on.prefix && cue.length > 4 && [...words].some((w) => w.startsWith(cue)))) {
      total += 1;
    } else if (
      on.misspellings &&
      cue.length >= topic.fuzzyFrom &&
      [...words].some((w) => !VOCABULARY.has(w) && misspelled(w, cue))
    ) {
      total += 0.75;
    }
  }
  return total;
}

function scorer(question: string, on: Parts): string {
  return scoreAll(question, on).best;
}

/** The winning topic and every topic that shares the top score. */
function scoreAll(question: string, on: Parts): { best: string; tied: string[] } {
  const q = normalize(question);
  const words = new Set(q.split(' '));
  let best = 'shrug';
  let strength = 0;
  const scores: [string, number][] = [];
  for (const topic of TOPICS) {
    const s = scoreTopic(q, words, topic, on);
    scores.push([topic.id, s]);
    if (s > strength) {
      best = topic.id;
      strength = s;
    }
  }
  const tied = strength > 0 ? scores.filter(([, s]) => s === strength).map(([id]) => id) : [];
  return { best, tied };
}

const ABLATION: Record<string, Parts> = {
  single_words_only: { phrases: false, prefix: false, misspellings: false },
  plus_phrases: { phrases: true, prefix: false, misspellings: false },
  plus_prefix: { phrases: true, prefix: true, misspellings: false },
  plus_misspellings: { phrases: true, prefix: true, misspellings: true },
};

test('evaluate Tanod on the question set', () => {
  const written = allWrittenReplies();
  const writtenV1 = v1.allWrittenReplies() as Written;
  expect(TOPICS.length).toBe(written.length);
  const rows = questions.map((q) => {
    const context = q.context ?? {};
    const byVariant: Record<string, string> = {};
    for (const [name, text] of Object.entries(variants[q.id])) {
      byVariant[name] = outcome(answer(text, context), written);
    }
    const ablation: Record<string, string> = {};
    for (const [name, on] of Object.entries(ABLATION)) ablation[name] = scorer(q.question, on);
    return {
      id: q.id,
      category: q.category,
      question: q.question,
      expected: q.expected,
      tanod: byVariant.original,
      baseline: baseline(q.question),
      baseline_content: baseline(q.question, STOPWORDS),
      tanod_v1: outcome(v1.answer(q.question, context) as Answer, writtenV1),
      ablation,
      // Topics sharing the full scorer's top score (more than one means a tie
      // that Tanod breaks by list order).
      tied_topics: scoreAll(q.question, ABLATION.plus_misspellings).tied,
      variants: byVariant,
    };
  });
  writeFileSync(
    here('./results/predictions.json'),
    JSON.stringify(
      {
        topics: TOPICS.map((t) => t.id),
        topics_v1: writtenV1.map((t) => t.id),
        rows,
      },
      null,
      2,
    ),
  );
  expect(rows.length).toBe(questions.length);
});
