// One Drive v3 files.list request. No content, provider links or next-page
// instructions flow into another tool. Only the owner dispatcher sees the text.
export const driveUnavailable = 'Google Drive is unavailable right now.';
const limit = 5;

function countsOnly(text) {
  return text.normalize('NFKC').toLowerCase().replace(/[^a-z]/g, '').includes('consoleiq');
}

function fileLine({ id, name }) {
  if (typeof id !== 'string' || !/^[A-Za-z0-9_-]{1,256}$/.test(id) ||
      typeof name !== 'string' || !name.trim() || name.length > 400) throw Error();
  // Keep each name in one code span. OpenClaw also parses control tags
  // independently of Markdown, so neutralize those before delivery.
  const label = name.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, ' ')
    .replaceAll('`', '′').replaceAll('[[', '［［').replace(/\bMEDIA\s*:/gi, 'MEDIA：');
  return '`' + label + '`\nhttps://drive.google.com/open?id=' + id;
}

export async function searchDrive(query, signal, token, read = fetch) {
  if (!token || typeof query !== 'string' || !query.trim() || query.length > 200 ||
      /[\p{Cc}\p{Zl}\p{Zp}]/u.test(query)) return driveUnavailable;
  try {
    signal.throwIfAborted();
    const literal = query.replaceAll('\\', '\\\\').replaceAll("'", "\\'");
    const url = new URL('https://www.googleapis.com/drive/v3/files');
    url.search = new URLSearchParams({
      q: "trashed = false and mimeType != 'application/vnd.google-apps.folder' and name contains '" + literal + "'",
      fields: 'incompleteSearch,nextPageToken,files(id,name)', pageSize: String(limit), spaces: 'drive',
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
    const lines = files.map(fileLine);
    if (countsOnly(query) || files.some(file => countsOnly(file.name))) {
      return (nextPageToken ? 'At least ' : '') + lines.length + (lines.length === 1 ? ' matching file.' : ' matching files.');
    }
    return lines.join('\n\n');
  } catch {
    return driveUnavailable;
  }
}
