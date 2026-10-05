import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import { BASE_URL } from '@/constants';

export async function changeAxes(
    dataset: Dataset,
    x_axis: string,
    y_axis: string,
    prev_data: any[]
): Promise<Array<Data>> {
    const payload = {
        dataset_id: dataset.id,
        word_for_x_axis: x_axis,
        word_for_y_axis: y_axis,
    };
    // Build the base URL
    let url = `${BASE_URL}/manipulate/${payload.dataset_id}`;

    // Create an array to hold query parameters
    const queryParams = [];

    // Conditionally add query parameters if they exist
    if (payload.word_for_x_axis) {
        queryParams.push(
            `word_for_x_axis=${encodeURIComponent(payload.word_for_x_axis)}`
        );
    }
    if (payload.word_for_y_axis) {
        queryParams.push(
            `word_for_y_axis=${encodeURIComponent(payload.word_for_y_axis)}`
        );
    }

    // Append the query parameters to the URL if any exist
    if (queryParams.length > 0) {
        url += `?${queryParams.join('&')}`;
    }

    try {
        const response = await fetch(url, {
            method: 'POST',
            credentials: 'include',
            headers: {
                'Content-Type': 'application/json',
            },
        });

        if (!response.ok) {
            throw new Error(
                'Network response was not ok ' + response.statusText
            );
        }

        const data = await response.json();

        return data;
    } catch (error) {
        console.error('Error:', error);
        return new Array<Data>();
    }
}

export async function fetchTimeSeriesData(
    dataset: Dataset,
    y_axis: string,
    time_window: 'years' | 'months'
): Promise<Array<Data>> {
    const url = `${BASE_URL}/timeseries/${dataset.id}?y_axis=${encodeURIComponent(y_axis)}&time_window=${time_window}`;

    try {
        const response = await fetch(url, {
            method: 'GET',
            credentials: 'include',
            headers: {
                'Content-Type': 'application/json',
            },
        });

        if (!response.ok) {
            throw new Error(
                'Network response was not ok ' + response.statusText
            );
        }

        const data = await response.json();
        return data as Array<Data>;
    } catch (error) {
        console.error('Error fetching time series data:', error);
        return [];
    }
}
