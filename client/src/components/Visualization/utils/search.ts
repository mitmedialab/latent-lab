import { LinearInterpolator } from '@deck.gl/core';

import ViewState from '../types/ViewState';

import SearchResult from '@/types/SearchResult';

export const onSearchResult = (
    searchResult: SearchResult,
    transformX: (x: number) => number,
    transformY: (y: number) => number,
    viewState: ViewState,
    setViewState: (viewState: ViewState) => void,
    zoomLevel: number
) => {
    const { x, y } = searchResult;
    const newTarget: [number, number, number] = [
        transformX(+x),
        transformY(+y),
        0,
    ];
    // Spread the existing viewState so constraints like maxZoom carry over —
    // otherwise the layer-toggle thresholds can be exceeded after a search.
    setViewState({
        ...viewState,
        target: newTarget,
        zoom: zoomLevel,
        transitionDuration: 1000,
        transitionInterpolator: new LinearInterpolator({
            transitionProps: ['target', 'zoom'],
        }),
        transitionEasing: (t: number) => -(Math.cos(Math.PI * t) - 1) / 2,
    });
};
