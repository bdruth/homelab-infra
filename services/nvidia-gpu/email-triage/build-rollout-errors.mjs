import { randomUUID } from 'node:crypto';

const [postgresId] = process.argv.slice(2);
if (!postgresId) throw new Error('Pass the rollout PostgreSQL credential ID.');

const trigger = {
  id: randomUUID(), name: 'Rollout workflow failed',
  type: 'n8n-nodes-base.errorTrigger', typeVersion: 1, position: [0, 0], parameters: {},
};
const selectMetadata = {
  id: randomUUID(), name: 'Select failure metadata',
  type: 'n8n-nodes-base.code', typeVersion: 2, position: [220, 0],
  parameters: {
    mode: 'runOnceForAllItems',
    jsCode: `
const event = $input.first().json;
const workflowId = event.workflow?.id;
if (typeof workflowId !== 'string' || !/^triage-rollout-[a-z0-9-]+$/.test(workflowId)) return [];
const executionId = String(event.execution?.id ?? '');
return [{ json: { workflowId, executionId: /^[0-9]+$/.test(executionId) ? executionId : '' } }];
`,
  },
};
const record = {
  id: randomUUID(), name: 'Record workflow failure',
  type: 'n8n-nodes-base.postgres', typeVersion: 2.6, position: [440, 0],
  parameters: {
    operation: 'executeQuery',
    query: `
WITH expired AS (
  DELETE FROM email_triage_rollout.workflow_failure
  WHERE recorded_at < statement_timestamp() - interval '30 days'
)
INSERT INTO email_triage_rollout.workflow_failure (workflow_id, execution_id)
VALUES ($1, NULLIF($2, ''))
ON CONFLICT (workflow_id, execution_id) DO NOTHING
`,
    options: { queryReplacement: '={{ [$json.workflowId, $json.executionId] }}' },
  },
  credentials: { postgres: { id: postgresId, name: 'Email triage ledger' } },
};
const edge = target => ({ node: target.name, type: 'main', index: 0 });
const connections = {
  [trigger.name]: { main: [[edge(selectMetadata)]] },
  [selectMetadata.name]: { main: [[edge(record)]] },
};
const settings = {
  executionOrder: 'v1', executionTimeout: 25, saveDataErrorExecution: 'none',
  saveDataSuccessExecution: 'none', saveExecutionProgress: false, saveManualExecutions: false,
};

console.log(JSON.stringify({
  name: 'Email triage - record rollout workflow failures',
  nodes: [trigger, selectMetadata, record], connections, settings,
}));
