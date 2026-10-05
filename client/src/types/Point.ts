export default interface Point {
    ix: number;
    text: string;
    x: number;
    y: number;
    height: number;
    aspect_ratio?: number;
    _visible_from?: number;
    blocked_by?: Point;
    fontSize?: number;
}
