// Runs the Tanod evaluation with the dashboard's Vitest, without adding it to
// the dashboard's own test suite. From dashboard/:
//   npx vitest run --config ../coursework/nlp-tanod/vitest.config.mjs
// Plain object (no import from 'vitest/config'): this folder has no node_modules.
import { fileURLToPath } from 'node:url';

export default {
  root: fileURLToPath(new URL('.', import.meta.url)),
  test: {
    include: ['tanod_eval.test.ts'],
    environment: 'node',
    globals: true,
  },
};
