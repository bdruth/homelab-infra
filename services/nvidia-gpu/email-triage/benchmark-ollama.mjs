import { categories, classifyResponse, instructions, prepare } from './classifier.mjs';
import { fixtures } from './fixtures.mjs';

// Emit a self-contained script that can run in the n8n container with no file mounts.
console.log(`
const categories = ${JSON.stringify(categories)};
const instructions = ${JSON.stringify(instructions)};
const fixtures = ${JSON.stringify(fixtures)};
${prepare.toString()}
${classifyResponse.toString()}

const url = 'http://10.89.1.1:11434/api/chat';
const model = 'qwen3.6:35b-a3b-q4_K_M';
for (const test of fixtures) {
  const prepared = prepare(test);
  const start = performance.now();
  let response;
  let metrics = {};
  if (!prepared.review) {
    try {
      const http = await fetch(url, {
        method: 'POST',
        headers: {'content-type': 'application/json'},
        signal: AbortSignal.timeout(240000),
        body: JSON.stringify({
          model, stream: false, think: false,
          options: {num_ctx: 2048, num_predict: 160, temperature: 0},
          messages: [{role: 'system', content: instructions}, {role: 'user', content: JSON.stringify(prepared.input)}],
        }),
      });
      if (!http.ok) throw new Error('Ollama HTTP ' + http.status);
      const answer = await http.json();
      response = {choices: [{finish_reason: answer.done_reason, message: answer.message}]};
      metrics = {
        promptTokens: answer.prompt_eval_count,
        completionTokens: answer.eval_count,
        loadMs: Math.round(answer.load_duration / 1e6),
        promptMs: Math.round(answer.prompt_eval_duration / 1e6),
        decodeMs: Math.round(answer.eval_duration / 1e6),
      };
    } catch (error) {
      metrics = {failure: error.name};
    }
  }
  const decision = classifyResponse(response, prepared);
  console.log(JSON.stringify({
    id: test.id, expected: test.expected, passed: test.expected === decision.category,
    elapsedMs: Math.round(performance.now() - start), ...decision, ...metrics,
  }));
}
`);
