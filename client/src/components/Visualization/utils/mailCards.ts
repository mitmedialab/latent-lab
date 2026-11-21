import { ACTIVE_BRAND } from '@/lib/brand/registry';

/**
 * Mail cards (ADR-082 addendum): a filescape Mail landscape has no tiles —
 * a prebuilt card per message would cost gigabytes of GPU memory at mailbox
 * size — so the map draws a card for each message IN VIEW, on demand, into
 * one small texture (hooks/useMailCards.ts). This file is the pure half:
 * which datasets get cards, which points, where each card sits in the
 * texture, and how a card is painted.
 *
 * Only the filescape build, and only a dataset mapped from Apple Mail. File
 * landscapes keep their real tiles and the Show Thumbnails switch.
 */

export interface MailCardData {
    id: number;
    title: string;
    date: string | null;
    snippet: string;
    sender?: string;
    attachments?: number | string;
    read?: string;
    flagged?: string;
}

/** One card in the texture, in texture pixels. 1.6 : 1. */
export const MAIL_CARD_WIDTH = 448;
export const MAIL_CARD_HEIGHT = 280;
export const MAIL_CARD_COLUMNS = 9;
export const MAIL_CARD_ROWS = 7;
/** Cards drawn at once: more than the density gate ever leaves on screen
 *  (it releases above 60 points), in a texture of at most 4032 × 1960. */
export const MAIL_CARD_SLOTS = MAIL_CARD_COLUMNS * MAIL_CARD_ROWS;
/** On-screen width of a card, in CSS pixels, where tiles first appear. */
export const MAIL_CARD_SCREEN_WIDTH = 220;

/** True for the one case that draws cards: filescape + an Apple Mail
 *  landscape. `brand` is a parameter for the tests. */
export function isMailCardDataset(
    dataset: { source_type?: string | null } | null | undefined,
    brand: string = ACTIVE_BRAND.slug
): boolean {
    return brand === 'filescape' && dataset?.source_type === 'apple_mail';
}

interface Positioned {
    id: number;
    x: number;
    y: number;
}

/** The points that get a card: all of them when they fit, else the `cap`
 *  nearest the view centre (the ones on screen, ahead of the pan margin).
 *  Returns `points` itself when nothing is cut, so its identity is stable. */
export function pickCardPoints<T extends Positioned>(
    points: readonly T[],
    centreX: number,
    centreY: number,
    cap: number = MAIL_CARD_SLOTS
): readonly T[] {
    if (points.length <= cap) return points;
    return points
        .map((p) => ({ p, d: (p.x - centreX) ** 2 + (p.y - centreY) ** 2 }))
        .sort((a, b) => a.d - b.d || a.p.id - b.p.id)
        .slice(0, cap)
        .map((e) => e.p);
}

export interface CardFrame {
    x: number;
    y: number;
    width: number;
    height: number;
    mask: boolean;
}

/** Where each card sits: row-major slots, and the texture size that holds
 *  exactly the rows in use (a handful of cards uploads a small texture). */
export function layoutCards(ids: readonly number[]): {
    mapping: Record<string, CardFrame>;
    width: number;
    height: number;
} {
    const mapping: Record<string, CardFrame> = {};
    const n = Math.min(ids.length, MAIL_CARD_SLOTS);
    for (let i = 0; i < n; i++) {
        mapping[String(ids[i])] = {
            x: (i % MAIL_CARD_COLUMNS) * MAIL_CARD_WIDTH,
            y: Math.floor(i / MAIL_CARD_COLUMNS) * MAIL_CARD_HEIGHT,
            width: MAIL_CARD_WIDTH,
            height: MAIL_CARD_HEIGHT,
            mask: false,
        };
    }
    const rows = Math.max(1, Math.ceil(n / MAIL_CARD_COLUMNS));
    return {
        mapping,
        width: Math.min(n || 1, MAIL_CARD_COLUMNS) * MAIL_CARD_WIDTH,
        height: rows * MAIL_CARD_HEIGHT,
    };
}

/** The letter in the sender's disc. */
export function senderInitial(sender: string | undefined | null): string {
    const match = (sender ?? '').match(/[\p{L}\p{N}]/u);
    return match ? match[0].toUpperCase() : '?';
}

const isYes = (v: unknown) => v === 'yes' || v === true;
export const isUnread = (card: MailCardData) => card.read === 'no';
export const isFlagged = (card: MailCardData) => isYes(card.flagged);
export function attachmentCount(card: MailCardData): number {
    const n = Number(card.attachments);
    return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

/** "14:05" today, "12 Mar" this year, "12 Mar 2023" before; '' undated. */
export function formatCardDate(iso: string | null | undefined, now: Date = new Date()): string {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    const sameDay =
        date.getFullYear() === now.getFullYear() &&
        date.getMonth() === now.getMonth() &&
        date.getDate() === now.getDate();
    if (sameDay) {
        return date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
    }
    return date.toLocaleDateString(undefined, {
        day: 'numeric',
        month: 'short',
        ...(date.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
    });
}

const ELLIPSIS = '…';

/** Clip one line to `maxWidth`, ending in an ellipsis when cut. */
export function fitLine(measure: (s: string) => number, text: string, maxWidth: number): string {
    if (measure(text) <= maxWidth) return text;
    let lo = 0;
    let hi = text.length;
    while (lo < hi) {
        const mid = Math.ceil((lo + hi) / 2);
        if (measure(text.slice(0, mid).trimEnd() + ELLIPSIS) <= maxWidth) lo = mid;
        else hi = mid - 1;
    }
    return text.slice(0, lo).trimEnd() + ELLIPSIS;
}

/** Word-wrap into at most `maxLines` lines; the last one is clipped with an
 *  ellipsis when text is left over. A word wider than a line is clipped. */
export function wrapLines(
    measure: (s: string) => number,
    text: string,
    maxWidth: number,
    maxLines: number
): string[] {
    const words = text.split(/\s+/).filter(Boolean);
    const lines: string[] = [];
    let line = '';
    for (let i = 0; i < words.length; i++) {
        const next = line ? `${line} ${words[i]}` : words[i];
        if (!line || measure(next) <= maxWidth) {
            line = next;
            continue;
        }
        if (lines.length === maxLines - 1) {
            lines.push(fitLine(measure, `${line} ${words.slice(i).join(' ')}`, maxWidth));
            return lines;
        }
        lines.push(fitLine(measure, line, maxWidth));
        line = words[i];
    }
    if (line) lines.push(fitLine(measure, line, maxWidth));
    return lines;
}

const FONT = '-apple-system, system-ui, "Helvetica Neue", Helvetica, Arial, sans-serif';
const INK = '#12202e';
const INK_SOFT = '#454c58';
const INK_MUTE = '#7b8492';
const ACCENT = '#0a78e6';
const FLAG = '#f08a24';

type Ctx = Pick<
    CanvasRenderingContext2D,
    | 'save'
    | 'restore'
    | 'beginPath'
    | 'rect'
    | 'clip'
    | 'arc'
    | 'fill'
    | 'fillRect'
    | 'fillText'
    | 'measureText'
> & { fillStyle: any; font: string; textAlign: CanvasTextAlign; textBaseline: CanvasTextBaseline };

/**
 * Paint one card into its slot at (x, y). The layer rounds the corners and
 * draws the cluster-coloured rim itself, so the slot is filled edge to edge.
 *
 *   ● A   Sender name                      12 Mar
 *         2 attachments
 *   Subject, up to two lines
 *   The first lines of the message, up to three…
 */
export function drawMailCard(
    ctx: Ctx,
    x: number,
    y: number,
    card: MailCardData,
    rgb: readonly number[],
    now: Date = new Date()
): void {
    const W = MAIL_CARD_WIDTH;
    const H = MAIL_CARD_HEIGHT;
    const PAD = 26;
    const measure = (s: string) => ctx.measureText(s).width;

    ctx.save();
    ctx.beginPath();
    ctx.rect(x, y, W, H);
    ctx.clip();
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(x, y, W, H);

    // Sender disc in the cluster's colour.
    const R = 30;
    const cx = x + PAD + R;
    const cy = y + PAD + R;
    ctx.fillStyle = `rgb(${rgb[0] ?? 120}, ${rgb[1] ?? 130}, ${rgb[2] ?? 145})`;
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#ffffff';
    ctx.font = `600 30px ${FONT}`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(senderInitial(card.sender), cx, cy + 1);

    // Date, right-aligned on the sender's line.
    ctx.textBaseline = 'alphabetic';
    const dateText = formatCardDate(card.date, now);
    ctx.font = `400 21px ${FONT}`;
    ctx.fillStyle = INK_MUTE;
    ctx.textAlign = 'right';
    if (dateText) ctx.fillText(dateText, x + W - PAD, y + PAD + 24);
    const dateWidth = dateText ? measure(dateText) + 14 : 0;

    // Sender (bold while unread, with the unread dot).
    ctx.textAlign = 'left';
    const textX = cx + R + 16;
    let senderX = textX;
    if (isUnread(card)) {
        ctx.fillStyle = ACCENT;
        ctx.beginPath();
        ctx.arc(textX + 7, y + PAD + 16, 7, 0, Math.PI * 2);
        ctx.fill();
        senderX += 22;
    }
    ctx.font = `${isUnread(card) ? 700 : 600} 25px ${FONT}`;
    ctx.fillStyle = INK;
    ctx.fillText(
        fitLine(measure, card.sender || 'Unknown sender', x + W - PAD - dateWidth - senderX),
        senderX,
        y + PAD + 24
    );

    // Second line: flag and attachments.
    const marks: string[] = [];
    const attachments = attachmentCount(card);
    if (attachments) marks.push(attachments === 1 ? '1 attachment' : `${attachments} attachments`);
    let markX = textX;
    if (isFlagged(card)) {
        ctx.fillStyle = FLAG;
        ctx.fillRect(markX, y + PAD + 37, 4, 20);
        ctx.fillRect(markX + 4, y + PAD + 37, 13, 11);
        markX += 26;
    }
    if (marks.length) {
        ctx.font = `400 20px ${FONT}`;
        ctx.fillStyle = INK_MUTE;
        ctx.fillText(marks.join(' · '), markX, y + PAD + 54);
    }

    // Subject, then the message's first lines.
    const bodyWidth = W - PAD * 2;
    let lineY = y + PAD + R * 2 + 38;
    ctx.font = `600 26px ${FONT}`;
    ctx.fillStyle = INK;
    const subject = wrapLines(measure, card.title || '(no subject)', bodyWidth, 2);
    for (const line of subject) {
        ctx.fillText(line, x + PAD, lineY);
        lineY += 32;
    }
    lineY += 4;
    ctx.font = `400 22px ${FONT}`;
    ctx.fillStyle = INK_SOFT;
    const room = Math.max(0, Math.floor((y + H - PAD + 8 - lineY) / 28) + 1);
    for (const line of wrapLines(measure, card.snippet || '', bodyWidth, Math.min(room, 4))) {
        ctx.fillText(line, x + PAD, lineY);
        lineY += 28;
    }
    ctx.restore();
}
