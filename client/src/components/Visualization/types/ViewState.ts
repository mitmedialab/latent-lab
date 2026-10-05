import { OrthographicViewState } from '@deck.gl/core';

interface ViewState extends OrthographicViewState {
    // target: number[];
    rotationX: number;
    rotationOrbit: number;
    zoom: number;
    minZoom: number;
    transitionDuration?: number;
    transitionInterpolator?: any;
    transitionEasing?: (t: number) => number;
}

export default ViewState;

// export default interface ViewState {
//   target: number[];
//   rotationX: number;
//   rotationOrbit: number;
//   zoom: number;
//   minZoom: number;
//   transitionDuration?: number;
//   transitionInterpolator?: any;
//   transitionEasing?: (t: number) => number;
// }
