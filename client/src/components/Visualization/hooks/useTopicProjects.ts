import { BASE_URL } from '@/constants';
import Topic from '@/types/Topic';
import { getJSONFromAPI } from '@/utils';
import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import FormattedTopic from '../types/FormattedTopic';

export const getMillisecondsFromMinutes = (minutes: number) => {
    const numOfSecondsInAMinute = 60;
    const numOfMillisecondsInASeconds = 1000;
    return minutes * numOfSecondsInAMinute * numOfMillisecondsInASeconds;
};

const fetchTopicProjectIds = async (topicId: number) => {
    return getJSONFromAPI<number[]>(BASE_URL + '/topic/' + topicId);
};

export const useTopicProjectIds = (topic: Topic | FormattedTopic) => {
    const topicId = topic?.topic_id;
    const { data } = useQuery({
        queryKey: ['topic project ids', topicId],
        queryFn: () => fetchTopicProjectIds(topicId),
        staleTime: getMillisecondsFromMinutes(10), // refetch every 10 minutes
        enabled: !!topicId, // only fetch if the topic_id is valid
        retry: 3, // retry failed queries 3 times
    });
    return useMemo(() => new Set(data || []), [data]);
};
