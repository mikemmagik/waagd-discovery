// Accept only the existing satire.v1 post response shape as importer evidence.
export function importerEvidence(body, post) {
  const data = body?.data;
  if (!body?.ok || !['created', 'duplicate'].includes(data?.outcome)) return null;
  const returned = data.post;
  if (returned?.source_item_id !== post.source_item_id || returned.url !== post.url ||
      returned.deleted_at !== null || returned.title !== post.title || returned.body !== post.body ||
      returned.preview?.image_url !== post.preview.image_url) return null;
  return { outcome: data.outcome, source_item_id: returned.source_item_id };
}
