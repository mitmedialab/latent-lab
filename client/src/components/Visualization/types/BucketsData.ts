import { BucketsLayerProperties } from './BucketLayerProperties';

export interface BucketsData {
    type: string;
    geometry: {
        type: string;
        coordinates: [
            [
                [number, number],
                [number, number],
                [number, number],
                [number, number],
                [number, number],
            ],
        ];
    };
    properties: BucketsLayerProperties;
}
