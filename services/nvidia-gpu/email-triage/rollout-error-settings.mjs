export function rolloutErrorSettings() {
  const handler = process.env.EMAIL_TRIAGE_ERROR_WORKFLOW_ID;
  const retainFailures = process.env.EMAIL_TRIAGE_SAVE_FAILED_EXECUTIONS === 'all';
  return {
    ...(handler && { errorWorkflow: handler }),
    saveDataErrorExecution: retainFailures ? 'all' : 'none',
  };
}
