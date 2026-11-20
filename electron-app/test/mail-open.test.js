const { test } = require('node:test');
const assert = require('node:assert');
const path = require('path');

const {
  mailMessagePath,
  messageIdFromEmlx,
  mailUrlFor,
  openMailMessage,
} = require('../native/mail-open');

const HOME = '/Users/someone';
const MSG = path.join(HOME, 'Library/Mail/V10/ACC/INBOX.mbox/DATA/Messages/12.emlx');

function emlx(headers) {
  const message = `${headers}\n\nBody text.\n`;
  return Buffer.from(`${Buffer.byteLength(message)}\n${message}`);
}

function fakeFs(buffer) {
  return {
    openSync: () => 3,
    readSync: (_fd, target) => (buffer ? buffer.copy(target) : 0),
    closeSync: () => {},
  };
}

function fakeShell({ externalFails = false, pathError = '' } = {}) {
  const calls = [];
  return {
    calls,
    openExternal: async (url) => {
      calls.push(['external', url]);
      if (externalFails) throw new Error('no handler');
    },
    openPath: async (p) => {
      calls.push(['path', p]);
      return pathError;
    },
  };
}

test('only .emlx files inside the Mail store are accepted', () => {
  assert.strictEqual(mailMessagePath(MSG, HOME), MSG);
  assert.strictEqual(mailMessagePath(`file://${MSG}`, HOME), MSG);
  assert.strictEqual(mailMessagePath(MSG.replace('12.emlx', '12.partial.emlx'), HOME), MSG.replace('12.emlx', '12.partial.emlx'));
  assert.strictEqual(mailMessagePath('/Users/someone/Documents/a.emlx', HOME), null);
  assert.strictEqual(mailMessagePath(path.join(HOME, 'Library/Mail/V10/x.plist'), HOME), null);
  assert.strictEqual(mailMessagePath(path.join(HOME, 'Library/Mail/../../other/a.emlx'), HOME), null);
  assert.strictEqual(mailMessagePath('', HOME), null);
  assert.strictEqual(mailMessagePath(undefined, HOME), null);
});

test('the Message-ID is read from the headers, whatever its case or folding', () => {
  assert.strictEqual(messageIdFromEmlx(emlx('Subject: Hi\nMessage-ID: <abc.123@example.com>')), 'abc.123@example.com');
  assert.strictEqual(messageIdFromEmlx(emlx('Message-Id:\r\n <folded@example.com>\r\nSubject: Hi')), 'folded@example.com');
  assert.strictEqual(messageIdFromEmlx(emlx('message-id: bare@example.com')), 'bare@example.com');
});

test('a missing, body-only or unsafe Message-ID reads as none', () => {
  assert.strictEqual(messageIdFromEmlx(emlx('Subject: Hi')), '');
  assert.strictEqual(messageIdFromEmlx(emlx('Subject: Hi\n\nMessage-ID: <inbody@example.com>')), '');
  assert.strictEqual(messageIdFromEmlx(emlx('Message-ID: <café@example.com>')), '');
  assert.strictEqual(messageIdFromEmlx(Buffer.alloc(0)), '');
});

test('the deep link percent-encodes the id inside angle brackets', () => {
  assert.strictEqual(mailUrlFor('a+b/c@example.com'), 'message://%3Ca%2Bb%2Fc%40example.com%3E');
});

test('a message with an id opens through the message:// scheme', async () => {
  const shell = fakeShell();
  const result = await openMailMessage({
    fs: fakeFs(emlx('Message-ID: <abc@example.com>')),
    shell,
    home: HOME,
    filePath: `file://${MSG}`,
  });
  assert.deepStrictEqual(result, { success: true, via: 'message-id' });
  assert.deepStrictEqual(shell.calls, [['external', 'message://%3Cabc%40example.com%3E']]);
});

test('no id, an unreadable file or a refused scheme falls back to the file', async () => {
  for (const [fs, shell] of [
    [fakeFs(emlx('Subject: Hi')), fakeShell()],
    [{ openSync: () => { throw new Error('EPERM'); } }, fakeShell()],
    [fakeFs(emlx('Message-ID: <abc@example.com>')), fakeShell({ externalFails: true })],
  ]) {
    const result = await openMailMessage({ fs, shell, home: HOME, filePath: MSG });
    assert.deepStrictEqual(result, { success: true, via: 'file' });
    assert.deepStrictEqual(shell.calls.at(-1), ['path', MSG]);
  }
});

test('a path outside the Mail store opens nothing', async () => {
  const shell = fakeShell();
  const result = await openMailMessage({ fs: fakeFs(null), shell, home: HOME, filePath: '/etc/passwd' });
  assert.strictEqual(result.success, false);
  assert.deepStrictEqual(shell.calls, []);
});

test('a failure to open the file is reported', async () => {
  const shell = fakeShell({ pathError: 'No application' });
  const result = await openMailMessage({ fs: fakeFs(emlx('Subject: Hi')), shell, home: HOME, filePath: MSG });
  assert.deepStrictEqual(result, { success: false, error: 'No application' });
});
