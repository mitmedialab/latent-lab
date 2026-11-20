/**
 * "Open in Mail" for the items of an Apple Mail landscape (ADR-082).
 *
 * A mail item's link is its `.emlx` file. Revealing that file in Finder is
 * rarely what the reader wants; this opens the message in Apple Mail
 * instead: by its Message-ID through Mail's `message://` URL scheme, which
 * finds the message wherever it is filed now, and — when the file carries
 * no Message-ID, or the scheme cannot be opened — by handing Mail the
 * `.emlx` file itself (Mail is its default application).
 *
 * The Message-ID is read from the file here, at click time, so landscapes
 * mapped before this existed need no re-sync. Only `.emlx` files under
 * ~/Library/Mail are ever touched: the path comes from the renderer.
 *
 * Pure: `fs`, `shell` and `home` are injected so the unit tests need no
 * Mail store and open nothing.
 */

const path = require('path');
const { mailRoot } = require('./mail-access');

// Headers end long before this in any real message.
const HEAD_BYTES = 64 * 1024;

/** The `.emlx` path when it is a message file inside the Mail store, else null. */
function mailMessagePath(filePath, home) {
  if (typeof filePath !== 'string' || !filePath) return null;
  const resolved = path.resolve(filePath.replace(/^file:\/\//, ''));
  const root = mailRoot(home) + path.sep;
  if (!resolved.startsWith(root)) return null;
  if (!/\.emlx$/i.test(resolved)) return null;
  return resolved;
}

/**
 * The Message-ID (without angle brackets) from the head of an `.emlx` file:
 * a byte-count line, then the RFC 822 message. '' when there is none.
 */
function messageIdFromEmlx(buffer) {
  const text = Buffer.isBuffer(buffer) ? buffer.toString('latin1') : String(buffer || '');
  const end = text.search(/\r?\n\r?\n/);
  const headers = (end >= 0 ? text.slice(0, end) : text).replace(/\r?\n[ \t]+/g, ' ');
  const match = /^message-id:\s*(.*)$/im.exec(headers);
  if (!match) return '';
  const bracketed = /<([^<>\s]+)>/.exec(match[1]);
  const id = (bracketed ? bracketed[1] : match[1]).trim();
  // One token, printable ASCII only: this becomes part of a URL the OS opens.
  return /^[\x21-\x7e]+$/.test(id) && !/[<>]/.test(id) ? id : '';
}

/** Mail's deep link for a Message-ID. */
function mailUrlFor(messageId) {
  return `message://%3C${encodeURIComponent(messageId)}%3E`;
}

function readHead(fs, filePath) {
  const fd = fs.openSync(filePath, 'r');
  try {
    const buffer = Buffer.alloc(HEAD_BYTES);
    const read = fs.readSync(fd, buffer, 0, HEAD_BYTES, 0);
    return buffer.subarray(0, read);
  } finally {
    fs.closeSync(fd);
  }
}

/**
 * @returns {Promise<{success: boolean, via?: 'message-id'|'file', error?: string}>}
 */
async function openMailMessage({ fs, shell, home, filePath }) {
  const target = mailMessagePath(filePath, home);
  if (!target) return { success: false, error: 'Not a message in the Mail store.' };

  let messageId = '';
  try {
    messageId = messageIdFromEmlx(readHead(fs, target));
  } catch (_) {
    messageId = '';
  }
  if (messageId) {
    try {
      await shell.openExternal(mailUrlFor(messageId));
      return { success: true, via: 'message-id' };
    } catch (_) {
      // Fall through to the file.
    }
  }
  const failure = await shell.openPath(target);
  if (failure) return { success: false, error: failure };
  return { success: true, via: 'file' };
}

module.exports = { mailMessagePath, messageIdFromEmlx, mailUrlFor, openMailMessage };
