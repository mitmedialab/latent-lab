import os

from sqlalchemy import insert
from tqdm import tqdm
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np
from sklearn.neighbors import NearestNeighbors

from .database import get_database, Object, Topic, ReducedTopic
from ..ai_client import get_embedding_response, get_embedding_model
from ..utils.logging import get_logger

# Get logger instance
logger = get_logger()

def chunk_and_commit(session, objects, chunk_size=1000):
    for i in tqdm(range(0, len(objects), chunk_size)):
        session.add_all(objects[i : i + chunk_size])
        session.commit()


def chunk_and_commit_insert(session, table, objects, chunk_size=1000):
    for i in tqdm(range(0, len(objects), chunk_size)):
        session.execute(insert(table).values(objects[i : i + chunk_size]))
        session.commit()

def get_top_N_topics_with_embeddings(dataset_id, num_topics=10):
    with next(get_database()) as session:
        top_topics_with_embeddings = (
            session.query(Topic.text, Topic.embedding, Topic.id)
            .filter(ReducedTopic.dataset_id == dataset_id)
            .join(ReducedTopic, ReducedTopic.topic_id == Topic.id)
            .order_by(ReducedTopic.ranking, ReducedTopic.text)
            .limit(num_topics)
            .all()
        )
        top_topics_with_embeddings = [
            {"text": topic.text, "embedding": topic.embedding, "id": topic.id}
            for topic in top_topics_with_embeddings
        ]
    return top_topics_with_embeddings

class TopicTreeNode:
    def __init__(self, topic_id: int = None, text: str = "", embedding = None):
        self.topic_id = topic_id
        self.topic_text = text
        self.embedding = embedding
        self.children: list[TopicTreeNode] = []

    def add_child(self, child_node):
        self.children.append(child_node)

    def get_num_nodes(self):
        count = 1

        for child in self.children:
            count += child.get_num_nodes()
        return count

    def get_node(self, topic_text):
        for node in self.children:
            if node.topic_text == topic_text:
                return node
        return None

    def __str__(self):
        return f"Topic ID: {self.topic_id}, Text: {self.topic_text}, embedding: {None if self.embedding == None else self.embedding[0]}"

    def __repr__(self):
        return self.__str__()
    
class TopicTreeHierarchy:
    def __init__(self, dataset_id: int):
        self.dataset_id = dataset_id
        self.root_node: TopicTreeNode = TopicTreeNode(text="ROOT NODE")

    def build_hierarchy(self, branching_factor: int, max_depth=float('inf')):
        """
        Recursively builds a topic hierarchy by assigning subtopics to their closest parent topics.
        """
        all_topics = get_top_N_topics_with_embeddings(self.dataset_id, None)

        # create TreeNode objects for each topic 
        topic_nodes = [TopicTreeNode(topic['id'], topic["text"], topic["embedding"]) for topic in all_topics]

        self.root_node.children = topic_nodes
        self.build_hierarchy_helper(self.root_node, branching_factor, max_depth)

        logger.debug(f"num of nodes in tree: {self.get_num_nodes()}")
        if max_depth == float('inf'):
            assert(len(topic_nodes) == self.get_num_nodes())

    def build_hierarchy_helper(self, centroid: TopicTreeNode, branching_factor: int, max_depth: int):
        new_centroids = centroid.children[:branching_factor]
        remaining_nodes = centroid.children[branching_factor:]
        # remove remaining nodes from children list
        centroid.children = new_centroids

        if len(remaining_nodes) == 0 or max_depth == 1:
            return

        # Convert embeddings into numpy arrays
        parent_embeddings = np.array([node.embedding for node in new_centroids])
        parent_classifications = np.array([node.topic_id for node in new_centroids])
        remaining_embeddings = np.array([node.embedding for node in remaining_nodes])

        # Fit the NearestNeighbors model and find the closest parent for each remaining node
        knn = NearestNeighbors(n_neighbors=1)
        knn.fit(parent_embeddings, parent_classifications)
        indices = knn.kneighbors(remaining_embeddings, return_distance=False)

        # Map remaining nodes to their closest parent nodes
        for node, index in zip(remaining_nodes, indices.flatten()):
            parent_node = new_centroids[index]
            parent_node.add_child(node)

        # Recursively build hierarchy for each new centroid
        for node in new_centroids:
            self.build_hierarchy_helper(node, branching_factor, max_depth-1)

    def remove_topics(self, removed_topics: set[str]):
        """
        Removes topics with topic_text in removed_topics from the hierarchy.
        Also removes their subtrees.
        """
        def prune_children(node: TopicTreeNode):
            new_children = []
            for child in node.children:
                if child.topic_text in removed_topics:
                    # Skip adding this child — effectively removing it and its entire subtree
                    continue
                prune_children(child)  # Recurse into valid child
                new_children.append(child)
            node.children = new_children

        prune_children(self.root_node)

    def add_topics(self, added_topics: dict[str, dict]):
        """
        Recursively adds new topics and their subtrees to the hierarchy.
        """
        def add_children(node: TopicTreeNode, topics: dict[str, dict]):
            for topic_text, child_topics in topics.items():
                child_node = node.get_node(topic_text)
                if child_node is None:
                    child_node = self.getNewTopicNode(topic_text)
                    node.children.append(child_node)
                add_children(child_node, child_topics)

        add_children(self.root_node, added_topics)

    def getNewTopicNode(self, topic_text):
        """
        Create a new TopicTreeNode (includes embedding) given the topic_text
        """
        embedding = get_embedding_response(input=topic_text, model=get_embedding_model())
        child_node = TopicTreeNode(text=topic_text, embedding=embedding)
        return child_node

    def get_nodes_at_depth(self, depth=1, node=None):
        if node == None:
            node = self.root_node

        if depth == 0:
            return [node]

        result = []
        for child in node.children:
            result.extend(self.get_nodes_at_depth(depth - 1, child))
        return result

    def get_num_nodes(self):
        """
        Get the number of nodes in the hierarchy, excluding the root node
        """
        num_nodes = self.root_node.get_num_nodes()
        rootnode_offset = 1
        return num_nodes - rootnode_offset

    def get_topic_hierarchy_dict(self, depth=1, node = None, hierarchy=None):
        """
        Create a nested dictionary mapping the topics to subtopics. 
        """
        if hierarchy is None:
            hierarchy = {}

        if node == None:
            node = self.root_node

        if depth == 0:
            return []

        for child in node.children:
            child_hierarchy = self.get_topic_hierarchy_dict(depth - 1, child, {})
            hierarchy[child.topic_text] = child_hierarchy
        return hierarchy

    def __str__(self):
        # Print the root node and all of its children hierarchically
        return self.print_tree(self.root_node, 0)

    def print_tree(self, node, level=0):
        """
        Recursively prints the tree starting from the given node.
        """
        prefix = "|-- "
        result = ""
        result += ("|  " * level) + prefix + str(node) + "\n"

        # Recursively print all child nodes, increasing the level of indentation
        for child in node.children:
            result += self.print_tree(child, level + 1)

        return result



# Number of objects assigned per streamed batch. Keeps peak memory O(batch)
# rather than O(dataset): at ~800k points the previous full-table load plus a
# dense N x dim float64 embedding matrix allocated ~10 GB and OOM'd the worker.
TOPIC_ASSIGNMENT_BATCH_SIZE = 10000


def get_projects_topic_assignment(dataset_ids, topics: list[TopicTreeNode]):
    """
    For all the projects in a given dataset_id, find the topic with the highest
    cosine similarity between the high-dimensional topic and project embedding.

    Objects are streamed and scored one batch at a time so peak memory stays
    O(batch) instead of materializing every ORM object and a dense N x dim
    embedding matrix at once. cosine_similarity is row-independent, so the
    batched argmax is numerically identical to scoring the whole matrix.
    """
    # Topic side is small (one row per leaf topic); build it once.
    filtered_topics = [topic for topic in topics if topic.embedding is not None]
    projects_topic_assignment: dict = {}
    if not filtered_topics:
        return projects_topic_assignment

    topics_matrix = np.asarray(
        [topic.embedding for topic in filtered_topics], dtype=np.float32
    )
    logger.debug(f"topics_matrix shape: {topics_matrix.shape}")

    def assign_batch(ids: list, embeddings: list) -> None:
        if not embeddings:
            return
        batch_matrix = np.asarray(embeddings, dtype=np.float32)
        similarity_matrix = cosine_similarity(batch_matrix, topics_matrix)
        topic_assignments = np.argmax(similarity_matrix, axis=1)
        for project_id, topic_index in zip(ids, topic_assignments):
            topic = filtered_topics[int(topic_index)].topic_text
            projects_topic_assignment.setdefault(topic, []).append(project_id)

    with next(get_database()) as session:
        # Fetch only id + embedding (not full ORM objects) and stream in chunks.
        query = (
            session.query(Object.id, Object.embedding)
            .filter(Object.dataset_id.in_(dataset_ids))
            .yield_per(TOPIC_ASSIGNMENT_BATCH_SIZE)
        )

        batch_ids: list = []
        batch_embeddings: list = []
        for project_id, embedding in query:
            if embedding is None:
                continue
            batch_ids.append(project_id)
            batch_embeddings.append(embedding)
            if len(batch_ids) >= TOPIC_ASSIGNMENT_BATCH_SIZE:
                assign_batch(batch_ids, batch_embeddings)
                batch_ids = []
                batch_embeddings = []
        assign_batch(batch_ids, batch_embeddings)

    return projects_topic_assignment

