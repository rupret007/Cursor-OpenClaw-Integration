// One Drive v3 files.list request. No content, provider links or next-page
// instructions flow into another tool. Only the owner dispatcher sees the text.
export const driveUnavailable = 'Google Drive is unavailable right now.';
const limit = 5;
const validId = id => typeof id === 'string' && /^[A-Za-z0-9_-]{1,256}$/.test(id);

function countsOnly(text) {
  return text.normalize('NFKC').toLowerCase().replace(/[^a-z]/g, '').includes('consoleiq');
}

// Only the host can approve a direct parent. A shortcut's target may be
// outside that folder, and approval never extends to unknown subfolders.
function allowDetails(files, detailFolderIds) {
  if (typeof detailFolderIds !== 'string') return false;
  const approved = detailFolderIds.split(',');
  return approved.every(validId) && files.every(({ parents, mimeType, name }) =>
    Array.isArray(parents) && parents.length === 1 && approved.includes(parents[0]) &&
    typeof mimeType === 'string' && /^\S+\/\S+$/.test(mimeType) &&
    !/^application\/vnd\.google-apps\.(shortcut|folder)\b/i.test(mimeType) && !countsOnly(name));
}

function fileLine({ id, name }) {
  // Keep each name in one code span. OpenClaw also parses control tags
  // independently of Markdown, so neutralize those before delivery.
  const label = name.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, ' ')
    .replaceAll('`', '′').replaceAll('[[', '［［').replace(/\bMEDIA\s*:/gi, 'MEDIA：');
  return '`' + label + '`\nhttps://drive.google.com/open?id=' + id;
}

export async function searchDrive(query, signal, token, read = fetch, { detailFolderIds, onMore } = {}) {
  if (!token || typeof query !== 'string' || !query.trim() || query.length > 200 ||
      /[\p{Cc}\p{Zl}\p{Zp}]/u.test(query)) return driveUnavailable;
  try {
    signal.throwIfAborted();
    const literal = query.replaceAll('\\', '\\\\').replaceAll("'", "\\'");
    const url = new URL('https://www.googleapis.com/drive/v3/files');
    url.search = new URLSearchParams({
      q: "trashed = false and mimeType != 'application/vnd.google-apps.folder' and name contains '" + literal + "'",
      fields: 'incompleteSearch,nextPageToken,files(id,name,parents,mimeType)', pageSize: String(limit), spaces: 'drive',
    });
    const response = await read(url, {
      method: 'GET', redirect: 'error', headers: { Authorization: 'Bearer ' + token },
      signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
    });
    if (response.status !== 200) return driveUnavailable;
    const { files, incompleteSearch, nextPageToken } = await response.json();
    signal.throwIfAborted();
    if (incompleteSearch || !Array.isArray(files) || files.length > limit) return driveUnavailable;
    if (!files.length) return nextPageToken ? driveUnavailable : 'I found no matching files in Drive.';
    if (files.some(({ id, name }) => !validId(id) || typeof name !== 'string' || !name.trim() || name.length > 400)) {
      return driveUnavailable;
    }
    if (countsOnly(query) || !allowDetails(files, detailFolderIds)) {
      return (nextPageToken ? 'At least ' : '') + files.length + (files.length === 1 ? ' matching file.' : ' matching files.');
    }
    if (nextPageToken) onMore?.();
    return files.map(fileLine).join('\n\n');
  } catch {
    return driveUnavailable;
  }
}
