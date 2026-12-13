// Sample responses, validated against the api's pydantic schemas by
// tests/unit/test_frontend_samples.py, so the mocks cannot drift from the real contract.
import capabilities from '../samples/capabilities.json'
import ingestStatus from '../samples/ingest-status.json'
import jobsWithFiltered from '../samples/jobs-with-filtered.json'
import jobs from '../samples/jobs.json'
import llmUsage from '../samples/llm-usage.json'
import type { Capabilities, IngestStatus, JobList, LlmUsage } from '../../api/types'

export const samples = {
  jobs: jobs as JobList,
  jobsWithFiltered: jobsWithFiltered as JobList,
  ingestStatus: ingestStatus as IngestStatus,
  capabilities: capabilities as Capabilities,
  llmUsage: llmUsage as LlmUsage,
}
