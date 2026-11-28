import { describe, expect, it } from 'vitest';
import { accusingWord } from './wording.js';

describe('accusingWord', () => {
  it('finds words that name wrongdoing, in any case', () => {
    expect(accusingWord('Possible FRAUD here')).toBe('fraud');
    expect(accusingWord('Fraudsters')).toBe('fraudsters');
    expect(accusingWord('the bidding was rigged')).toBe('rigged');
    expect(accusingWord('Corruption?')).toBe('corruption');
    expect(accusingWord('a kickback scheme')).toBe('kickback');
  });

  it('lets ordinary review notes through', () => {
    expect(accusingWord('Checked the notice; ten lots of one road project.')).toBeNull();
    expect(
      accusingWord('Price above comparable contracts; asked for the bill of quantities.'),
    ).toBeNull();
    // Whole words only.
    expect(accusingWord('Steel works for the bridge approach')).toBeNull();
  });
});
