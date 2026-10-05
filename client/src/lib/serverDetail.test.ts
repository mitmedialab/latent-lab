import { describe, it, expect } from 'vitest';

import { serverDetail } from './serverDetail';

describe('serverDetail', () => {
    it("returns a FastAPI 4xx's string detail", () => {
        expect(serverDetail(422, JSON.stringify({ detail: 'No watch history found in YouTube.' })))
            .toBe('No watch history found in YouTube.');
        expect(serverDetail(400, '{"detail":"  Unsupported file type  "}')).toBe('Unsupported file type');
    });

    it('never surfaces a proxy error page, a 5xx, or a non-string detail', () => {
        // nginx's own error page, as a proxied deployment hands it back.
        expect(serverDetail(500, '<html><head><title>500 Internal Server Error</title></head></html>')).toBeNull();
        expect(serverDetail(502, '{"detail":"upstream"}')).toBeNull();
        expect(serverDetail(413, '<html>413 Request Entity Too Large</html>')).toBeNull();
        // A pydantic validation error's detail is a list of objects.
        expect(serverDetail(422, JSON.stringify({ detail: [{ loc: ['body', 'slug'], msg: 'field required' }] }))).toBeNull();
        expect(serverDetail(400, '{"detail":""}')).toBeNull();
        expect(serverDetail(200, '{"detail":"fine"}')).toBeNull();
        expect(serverDetail(400, 'not json')).toBeNull();
    });
});
