import http from 'k6/http';
import exec from 'k6/execution';
import { check, sleep } from 'k6';

const base = (__ENV.RAGENT_BASE_URL || 'http://localhost:3100').replace(/\/$/, '');
const operation = __ENV.RAGENT_LOAD_OPERATION || 'search';
const users = Number(__ENV.RAGENT_VUS || 10);
const maxP95 = Number(__ENV.RAGENT_P95_MS || 0);
const maxErrors = Number(__ENV.RAGENT_MAX_ERROR_RATE || 0);
const question = __ENV.RAGENT_LOAD_QUESTION || 'What is the purchase approval deadline?';
const tokenFile = __ENV.RAGENT_TOKEN_FILE;
const tokens = tokenFile ? JSON.parse(open(tokenFile)) : [];

if (!['search', 'chat', 'workflows'].includes(operation)) {
  throw new Error('RAGENT_LOAD_OPERATION must be search, chat, or workflows');
}
if (!Number.isInteger(users) || users < 1 || !Array.isArray(tokens) || tokens.length < users
    || new Set(tokens).size !== tokens.length || tokens.some(value => typeof value !== 'string' || !value.trim())) {
  throw new Error('Provide one distinct authorized bearer token per virtual user in RAGENT_TOKEN_FILE');
}
if (!Number.isFinite(maxP95) || maxP95 <= 0 || !Number.isFinite(maxErrors) || maxErrors <= 0 || maxErrors > 1) {
  throw new Error('Set the endpoint SLOs via RAGENT_P95_MS and RAGENT_MAX_ERROR_RATE');
}

export const options = {
  scenarios: {
    endpoint: { executor: 'constant-vus', vus: users, duration: __ENV.RAGENT_DURATION || '30s' },
  },
  thresholds: {
    http_req_duration: [`p(95)<${maxP95}`],
    http_req_failed: [`rate<${maxErrors}`],
    checks: ['rate==1'],
  },
  discardResponseBodies: false,
};

export default function () {
  const request = {
    headers: { Authorization: `Bearer ${tokens[exec.vu.idInTest - 1]}`, 'Content-Type': 'application/json' },
    tags: { endpoint: operation },
  };
  const response = operation === 'workflows'
    ? http.get(`${base}/v1/agent/workflows`, request)
    : http.post(`${base}/v1/${operation}`,
      JSON.stringify(operation === 'chat' ? { question } : { query: question }), request);
  check(response, {
    'authorized response with expected payload': (result) => {
      if (result.status !== 200) return false;
      try {
        const body = result.json();
        return operation === 'chat'
          ? body.status === 'answered' && Array.isArray(body.citations) && body.citations.length > 0
          : Array.isArray(body) && body.length > 0;
      } catch {
        return false;
      }
    },
  });
  const thinkTime = Number(__ENV.RAGENT_THINK_SECONDS || 1);
  if (thinkTime > 0) sleep(thinkTime);
}
