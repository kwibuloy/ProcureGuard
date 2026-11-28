/**
 * Review notes and reply summaries are public. A flag means a contract is
 * statistically unusual and warrants review, never that anyone did wrong, so
 * text that names wrongdoing is refused before it is stored. The reviewer is
 * asked to describe what was checked instead.
 */
const ACCUSING = [
  /\bcorrupt(ion|ed)?\b/,
  /\bfraud(ulent|ster)?s?\b/,
  /\brigg(ed|ing)\b/,
  /\bcollu(de|ded|ding|sion|sive)\b/,
  /\bguilty\b/,
  /\bcriminals?\b/,
  /\billegal(ly)?\b/,
  /\bkickbacks?\b/,
  /\bbrib(e|es|ed|ery|ing)\b/,
  /\b(steal|stole|stolen|theft)\b/,
  /\bscam(s|med)?\b/,
  /\bplunder(ed)?\b/,
  /\bembezzl(e|ed|ement|ing)\b/,
  /\bghost projects?\b/,
];

/** The first word in `text` that claims wrongdoing, or null when there is none. */
export function accusingWord(text: string): string | null {
  const lower = text.toLowerCase();
  for (const pattern of ACCUSING) {
    const found = lower.match(pattern);
    if (found) return found[0];
  }
  return null;
}

export const wordingError = (word: string) =>
  `Notes are public, and a flag is not a finding of wrongdoing. Describe what was checked ` +
  `and found in the records, without words such as "${word}".`;
