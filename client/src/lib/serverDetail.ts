/**
 * The user-facing message of a FastAPI 4xx (`{"detail": "..."}`), or null
 * for anything else — an HTML error page from the proxy, a 5xx, a
 * validation error whose `detail` is a list. Only a string detail is safe
 * to put in front of the user verbatim.
 */
export function serverDetail(status: number, body: string): string | null {
    if (status < 400 || status >= 500) return null;
    try {
        const parsed = JSON.parse(body);
        return typeof parsed?.detail === 'string' && parsed.detail.trim()
            ? parsed.detail.trim()
            : null;
    } catch {
        return null;
    }
}
