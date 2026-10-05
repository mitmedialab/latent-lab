import { RBush3D } from 'rbush-3d';

import Point from './Point';
import Point3d from './Point3d';

export default class DepthTree extends RBush3D {
    scale_factor: number;
    mindepth: number;
    maxdepth: number;

    constructor(scale_factor = 0.5, zoom = [0.1, 1000]) {
        // scale factor used to determine how quickly points scale.
        // Not implemented.
        // size = exp(log(k) * scale_factor);

        super();
        this.scale_factor = scale_factor;
        this.mindepth = zoom[0];
        this.maxdepth = zoom[1];
    }

    _accessor(p: Point) {
        return [p.x, p.y];
    }

    max_collision_depth(p1: Point, p2: Point) {
        const [x1, y1] = this._accessor(p1);
        const [x2, y2] = this._accessor(p2);
        // The zoom factor after which two points do not collide with each other.

        if (p1.aspect_ratio === undefined) {
            throw Error(`Error getting aspect ratio for ${JSON.stringify(p1)}`);
        }

        if (p2.aspect_ratio === undefined) {
            throw Error(`Error getting aspect ratio for ${JSON.stringify(p2)}`);
        }

        // First x
        let diff = Math.abs(x1 - x2);
        let extension =
            (p1.aspect_ratio * p1.height) / 2 +
            (p2.aspect_ratio * p2.height) / 2;
        let max_overlap = extension / diff;

        // Then y
        diff = Math.abs(y1 - y2);
        extension = p1.height / 2 + p2.height / 2;
        max_overlap = Math.min(extension / diff, max_overlap);
        return max_overlap;
    }

    accessor(f: (p: Point) => any) {
        this._accessor = f;
        return this;
    }

    to3d(point: Point, zoom: number = 1, maxZ: number | undefined = undefined) {
        // Each point should have a center, an aspect ratio, and a height.

        // The height is the pixel height at a zoom level of one.

        const [x, y] = this._accessor(point);
        const { aspect_ratio, height } = point;

        if (aspect_ratio === undefined) {
            throw Error(
                `Error getting aspect ratio for ${JSON.stringify(point)}`
            );
        }

        const p = {
            minX: x - (aspect_ratio * height) / zoom,
            maxX: x + (aspect_ratio * height) / zoom,
            minY: y - height / zoom,
            maxY: y + height / zoom,
            minZ: zoom,
            maxZ: maxZ || this.maxdepth,
            data: point,
        };

        if (isNaN(height)) throw 'Missing Height: ' + JSON.stringify(point);
        if (isNaN(x) || isNaN(y))
            throw 'Missing position' + JSON.stringify(point);

        return p;
    }

    insertPoint(point: Point, mindepth: number = 1) {
        const p3d = this.to3d(point, mindepth, this.maxdepth);
        if (!this.collides(p3d)) {
            if (mindepth <= this.mindepth) {
                // It's visible from the minimum depth.
                p3d.data._visible_from = mindepth;
                super.insert(p3d);
            } else {
                // If we can't find the colliders, try inserting it twice as high up.
                this.insertPoint(point, mindepth / 2);
            }
        } else {
            this.insert_after_collisions(p3d);
        }
    }

    insert_after_collisions(p3d: Point3d) {
        // The depth until which we're hidden.
        let hidden_until = 0;
        // The node hiding this one.
        let hidden_by = undefined;
        for (const overlapper of this.search(p3d)) {
            // Find the most closely overlapping 3d block.
            // Although the other ones will retain 3d blocks that extend all the way down to the
            // bottom of the depth tree and so collide with this, it's guaranteed that their *data*
            // will not. And it means we can avoid unnecessary trees.

            const blocked_until = this.max_collision_depth(
                p3d.data,
                overlapper.data
            );
            if (blocked_until > hidden_until) {
                hidden_until = blocked_until;
                hidden_by = overlapper;
            }
        }
        if (hidden_by && hidden_until < this.maxdepth) {
            // Remove the blocker and replace it by two new 3d rectangles.
            const hid_data = hidden_by.data;
            const hid_start = hidden_by.minZ;
            this.remove(hidden_by);
            // Down from here.
            super.insert(this.to3d(hid_data, hidden_until));
            // Up until this point.
            super.insert(this.to3d(hid_data, hid_start, hidden_until));
            // Insert the new point
            p3d.data.blocked_by = hid_data;
            const revised_3d = this.to3d(p3d.data, hidden_until);
            revised_3d.data._visible_from = hidden_until;
            super.insert(revised_3d);
        }
    }
}
