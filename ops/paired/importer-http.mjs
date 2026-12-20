import { importerEvidence } from './site-response.mjs';

export async function postImporterIntent(base, token, post) {
  const response = await fetch(base + '/api/posts', {method: 'POST', redirect: 'error',
    signal: AbortSignal.timeout(10000), headers: { Authorization: `Bearer ${token}`,
    'Content-Type': 'application/json' }, body: JSON.stringify(post) });
  if (!response.ok) return 'uncertain';
  const evidence = importerEvidence(await response.json(), post);
  if (!evidence) return 'uncertain';
  return evidence;
}
