import Point from './Point';

export default interface Point3d {
    minX: number;
    maxX: number;
    minY: number;
    maxY: number;
    minZ: number;
    maxZ: number;
    data: Point;
}
