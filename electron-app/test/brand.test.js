'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const { PRESENTATIONS, presentationFor, pageQuery } = require('../native/brand');

const STATIC = path.join(__dirname, '..', 'static');

test('a packaged filescape build presents as filescape, light, lower-case f', () => {
  const p = presentationFor('filescape');
  assert.equal(p.name, 'filescape');
  assert.equal(p.theme, 'light');
  assert.equal(p.startingTitle, 'Starting filescape…');
  assert.equal(p.setupTitle, 'Setting up filescape');
  assert.doesNotMatch(p.startingTitle + p.setupTitle, /Filescape|Latent/);
});

test('no brand (dev run), unknown or odd-cased brands fall back to the platform look', () => {
  for (const b of [null, undefined, '', '  ', 'nope', 42]) {
    assert.equal(presentationFor(b).name, 'Latent Lab', `brand ${String(b)}`);
    assert.equal(presentationFor(b).theme, 'dark');
  }
  assert.equal(presentationFor(' FileScape ').name, 'filescape');
});

test('pageQuery gives each page its own title and everything it renders', () => {
  assert.deepEqual(pageQuery('filescape', 'splash'), {
    brand: 'filescape',
    name: 'filescape',
    title: 'Starting filescape…',
    icon: '../build/icons/filescape/icon-small.svg',
    theme: 'light',
  });
  assert.equal(pageQuery('filescape', 'setup').title, 'Setting up filescape');
  assert.equal(pageQuery(null).title, 'Latent Lab is starting…');
  assert.equal(pageQuery(null, 'setup').title, 'Setting up Latent Lab');
});

test('every brand icon ships in the bundle (resolves from static/)', () => {
  for (const p of Object.values(PRESENTATIONS)) {
    const file = path.resolve(STATIC, p.icon);
    assert.ok(fs.existsSync(file), `${p.brand}: missing ${p.icon}`);
  }
});

test('both launcher pages take the brand from the query string', () => {
  for (const page of ['splash.html', 'setup.html']) {
    const html = fs.readFileSync(path.join(STATIC, page), 'utf8');
    for (const key of ['title', 'icon', 'name', 'theme']) {
      assert.match(html, new RegExp(`q\\.get\\(["']${key}["']\\)`), `${page} ignores ${key}`);
    }
    assert.match(html, /id="title"/, `${page}: no title hook`);
    assert.match(html, /id="logo"/, `${page}: no logo hook`);
    assert.match(html, /html\.theme-light/, `${page}: no light theme`);
  }
});
