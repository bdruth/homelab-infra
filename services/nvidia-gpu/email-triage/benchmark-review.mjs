import { categories, classifyResponse, classifyReviewedWindows, instructions, prepare, shouldRetryHttp } from './classifier.mjs';
import { fixtures } from './fixtures.mjs';

const cases = fixtures.filter(({id}) => [
  'routine-conditional', 'returned', 'oauth-confirmation', 'browser-login-confirmation',
  'blocked-suspicious-sign-in', 'deadline', 'injection', 'quoted-exception',
].includes(id));
cases.push(
  {id: 'routine-delivery', subject: 'Your order was delivered',
    body: 'Your order was left at the front door this afternoon. You can see delivery details in your order history.',
    expected: 'routine'},
  {id: 'late-overdue', subject: 'Update on your account',
    body: Array.from({length: 205}, (_, i) =>
      'Reference ' + (i + 1) + '. The packet includes itemized notes, extra background, and a summary of the account documents.'
    ).join('\n') + '\n\nYour account is now overdue. Your scheduled payment failed and a late fee has been applied.',
    expected: 'payment_exception', requireWindows: true},
);

// Print a self-contained benchmark for the same review endpoints the workflow uses.
console.log(`
import { request } from 'node:http';
const categories = ${JSON.stringify(categories)};
const instructions = ${JSON.stringify(instructions)};
const cases = ${JSON.stringify(cases)};
${classifyResponse.toString()}
${classifyReviewedWindows.toString()}
${prepare.toString()}
${shouldRetryHttp.toString()}

const port = Number(process.argv[2]);
if (![18082, 18083].includes(port) || !process.env.COLI_API_KEY) throw new Error('Local review credentials and port required.');
for (const fixture of cases) {
  const prepared = prepare(fixture);
  const started = performance.now();
  let response;
  let decision;
  try {
    const payload = JSON.stringify({messages: [
      {role: 'system', content: instructions},
      {role: 'user', content: JSON.stringify(prepared.input)},
    ]});
    response = await new Promise((resolve, reject) => {
      const req = request('http://127.0.0.1:' + port + '/review', {
        method: 'POST', headers: {'Authorization': 'Bearer ' + process.env.COLI_API_KEY,
          'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload)},
      }, async reply => {
        try {
          const chunks = [];
          for await (const chunk of reply) chunks.push(chunk);
          resolve({statusCode: reply.statusCode, body: JSON.parse(Buffer.concat(chunks).toString('utf8'))});
        } catch (error) { reject(error); }
      });
      req.on('error', reject);
      const deadline = setTimeout(() => req.destroy(new Error('Review timed out')), 3240000);
      req.on('close', () => clearTimeout(deadline));
      req.end(payload);
    });
    decision = classifyReviewedWindows(response, prepared);
  } catch {
    decision = {category: 'uncertain', reason: 'benchmark_transport_failed'};
  }
  const windows = response?.body?.windows?.length ?? 0;
  const passed = decision.category === fixture.expected &&
    (!fixture.requireWindows || (response?.body?.complete === true && windows > 1));
  console.log(JSON.stringify({
    fixture: fixture.id, expected: fixture.expected, actual: decision.category, reason: decision.reason,
    passed, complete: response?.body?.complete, windows, seconds: Math.round((performance.now() - started) / 1000),
  }));
  if (!passed) process.exitCode = 1;
}
`);
