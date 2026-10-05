import { ScatterplotLayer } from '@deck.gl/layers';
import type { GetPickingInfoParams, PickingInfo } from '@deck.gl/core';

/**
 * ScatterplotLayer fed with pre-built typed-array attributes
 * (`data: {length, attributes, objects}` — see utils/pointBuffers.ts).
 *
 * deck.gl only fills `info.object` for picking when `data` is a plain
 * array; with a binary data container it leaves it undefined. The dot
 * layer's hover / click / tooltip handlers all read `info.object`, so this
 * subclass resolves it from the container's `objects` list, keeping the
 * callbacks identical to the accessor-based layer it replaced.
 */
export default class PointsLayer<DataT = any> extends ScatterplotLayer<DataT> {
    static layerName = 'PointsLayer';

    getPickingInfo(params: GetPickingInfoParams): PickingInfo {
        const info = super.getPickingInfo(params);
        const data = this.props.data as { objects?: readonly DataT[] } | undefined;
        if (info.index >= 0 && data && data.objects) {
            info.object = data.objects[info.index];
        }
        return info;
    }
}
