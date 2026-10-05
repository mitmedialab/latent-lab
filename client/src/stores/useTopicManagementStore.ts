import { create } from 'zustand';

interface TopicManagementState {
    // Core topic state
    numTopics: number;
    topicId: number | null;
    clusterList: Set<string | number>;
    kValue: number;

    // User topic management
    newUserTopic: string;
    pendingNewUserTopics: Set<string | number>;
    pendingDeletedUserTopics: Set<string | number>;

    // API operations - injected functions
    updateClusterListFn?: (clusterList: any) => boolean;
    updateKMeansFn?: (k: number) => boolean;
}

interface TopicManagementStore extends TopicManagementState {
    // Core topic actions
    setNumTopics: (numTopics: number) => void;
    setTopicId: (topicId: number | null) => void;
    setKValue: (kValue: number) => void;

    // Cluster list actions
    setClusterList: (clusterList: Set<string | number>) => void;
    addToClusterList: (item: string | number) => void;
    removeFromClusterList: (item: string | number) => void;
    toggleClusterListItem: (item: string | number) => void;
    clearClusterList: () => void;
    initializeClusterListFromData: (data: any[]) => void;

    // User topic actions
    setNewUserTopic: (topic: string) => void;
    clearNewUserTopic: () => void;

    // Pending new user topics
    setPendingNewUserTopics: (topics: Set<string | number>) => void;
    addPendingNewUserTopic: (topic: string | number) => void;
    removePendingNewUserTopic: (topic: string | number) => void;
    clearPendingNewUserTopics: () => void;

    // Pending deleted user topics
    setPendingDeletedUserTopics: (topics: Set<string | number>) => void;
    addPendingDeletedUserTopic: (topic: string | number) => void;
    removePendingDeletedUserTopic: (topic: string | number) => void;
    clearPendingDeletedUserTopics: () => void;

    // API dependency injection
    setUpdateFunctions: (
        updateClusterListFn: (clusterList: any) => boolean,
        updateKMeansFn: (k: number) => boolean
    ) => void;

    // API operations
    sendClusterListUpdate: () => void;
    sendKMeansUpdate: (k?: number) => void;
    clearAllPendingTopics: () => void;

    // Bulk operations
    resetAllTopicState: () => void;

    // Utility getters
    hasClusterItems: () => boolean;
    hasPendingNewTopics: () => boolean;
    hasPendingDeletedTopics: () => boolean;
    getClusterListArray: () => (string | number)[];
    getPendingNewTopicsArray: () => (string | number)[];
    getPendingDeletedTopicsArray: () => (string | number)[];
}

export const useTopicManagementStore = create<TopicManagementStore>(
    (set, get) => ({
        // Initial state
        numTopics: 200,
        topicId: null,
        clusterList: new Set(),
        kValue: 5,
        newUserTopic: '',
        pendingNewUserTopics: new Set(),
        pendingDeletedUserTopics: new Set(),
        updateClusterListFn: undefined,
        updateKMeansFn: undefined,

        // Core topic actions
        setNumTopics: (numTopics) => set({ numTopics }),
        setTopicId: (topicId) => set({ topicId }),
        setKValue: (kValue) => set({ kValue }),

        // Cluster list actions
        setClusterList: (clusterList) =>
            set({ clusterList: new Set(clusterList) }),

        addToClusterList: (item) =>
            set((state) => {
                const newClusterList = new Set(state.clusterList);
                newClusterList.add(item);
                return { clusterList: newClusterList };
            }),

        removeFromClusterList: (item) =>
            set((state) => {
                const newClusterList = new Set(state.clusterList);
                newClusterList.delete(item);
                return { clusterList: newClusterList };
            }),

        toggleClusterListItem: (item) =>
            set((state) => {
                const newClusterList = new Set(state.clusterList);
                if (newClusterList.has(item)) {
                    newClusterList.delete(item);
                } else {
                    newClusterList.add(item);
                }
                return { clusterList: newClusterList };
            }),

        clearClusterList: () => set({ clusterList: new Set() }),

        initializeClusterListFromData: (data) => {
            const allClusterTopics = new Set(
                Array.from(
                    new Set(
                        data.map((item) => item.cluster_topic).filter(Boolean)
                    )
                )
            );
            set({ clusterList: allClusterTopics });
        },

        // User topic actions
        setNewUserTopic: (topic) => set({ newUserTopic: topic }),
        clearNewUserTopic: () => set({ newUserTopic: '' }),

        // Pending new user topics
        setPendingNewUserTopics: (topics) =>
            set({ pendingNewUserTopics: new Set(topics) }),

        addPendingNewUserTopic: (topic) =>
            set((state) => {
                const newTopics = new Set(state.pendingNewUserTopics);
                newTopics.add(topic);
                return { pendingNewUserTopics: newTopics };
            }),

        removePendingNewUserTopic: (topic) =>
            set((state) => {
                const newTopics = new Set(state.pendingNewUserTopics);
                newTopics.delete(topic);
                return { pendingNewUserTopics: newTopics };
            }),

        clearPendingNewUserTopics: () =>
            set({ pendingNewUserTopics: new Set() }),

        // Pending deleted user topics
        setPendingDeletedUserTopics: (topics) =>
            set({ pendingDeletedUserTopics: new Set(topics) }),

        addPendingDeletedUserTopic: (topic) =>
            set((state) => {
                const newTopics = new Set(state.pendingDeletedUserTopics);
                newTopics.add(topic);
                return { pendingDeletedUserTopics: newTopics };
            }),

        removePendingDeletedUserTopic: (topic) =>
            set((state) => {
                const newTopics = new Set(state.pendingDeletedUserTopics);
                newTopics.delete(topic);
                return { pendingDeletedUserTopics: newTopics };
            }),

        clearPendingDeletedUserTopics: () =>
            set({ pendingDeletedUserTopics: new Set() }),

        // API dependency injection
        setUpdateFunctions: (updateClusterListFn, updateKMeansFn) =>
            set({
                updateClusterListFn,
                updateKMeansFn,
            }),

        // API operations
        sendClusterListUpdate: () => {
            const { clusterList, updateClusterListFn } = get();
            if (updateClusterListFn) {
                updateClusterListFn(Array.from(clusterList));
            }
        },

        sendKMeansUpdate: (k) => {
            const { kValue, updateKMeansFn } = get();
            const valueToUse = k !== undefined ? k : kValue;
            if (updateKMeansFn) {
                updateKMeansFn(valueToUse);
            }
        },

        clearAllPendingTopics: () =>
            set({
                pendingNewUserTopics: new Set(),
                pendingDeletedUserTopics: new Set(),
            }),

        // Bulk operations
        resetAllTopicState: () =>
            set({
                numTopics: 200,
                topicId: null,
                clusterList: new Set(),
                kValue: 5,
                newUserTopic: '',
                pendingNewUserTopics: new Set(),
                pendingDeletedUserTopics: new Set(),
                updateClusterListFn: undefined,
                updateKMeansFn: undefined,
            }),

        // Utility getters
        hasClusterItems: () => get().clusterList.size > 0,
        hasPendingNewTopics: () => get().pendingNewUserTopics.size > 0,
        hasPendingDeletedTopics: () => get().pendingDeletedUserTopics.size > 0,
        getClusterListArray: () => Array.from(get().clusterList),
        getPendingNewTopicsArray: () => Array.from(get().pendingNewUserTopics),
        getPendingDeletedTopicsArray: () =>
            Array.from(get().pendingDeletedUserTopics),
    })
);
