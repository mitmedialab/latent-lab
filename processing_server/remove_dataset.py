import sys
from dotenv import load_dotenv
from tqdm import tqdm

from shared.database import get_database
from utils.database import remove_entire_dataset_from_database
from shared.utils.logging import get_logger

load_dotenv()
logger = get_logger()

if __name__ == "__main__":
    if len(sys.argv) < 2:
        logger.error("Usage: python remove_dataset.py <number1> <number2> ...")
        sys.exit(1)

    dataset_ids = sys.argv[1:]
    logger.info(f"Starting dataset removal process for {len(dataset_ids)} datasets...")

    success_ids = []
    failed_ids = []

    # --- Pass 1: initial removal attempt ---
    for dataset_id in tqdm(dataset_ids, desc="Removing datasets", unit="dataset"):
        try:
            dataset_id_int = int(dataset_id)
            remove_entire_dataset_from_database(dataset_id_int)
            logger.info(f"✅ Removed dataset {dataset_id_int}")
            success_ids.append(dataset_id_int)
        except ValueError:
            logger.error(f"❌ Invalid dataset ID format: {dataset_id}")
            failed_ids.append(dataset_id)
        except Exception as e:
            logger.error(f"❌ Error removing dataset {dataset_id}: {e}", exc_info=True)
            failed_ids.append(dataset_id)

    # --- Optional Pass 2: retry failed ones once ---
    if failed_ids:
        logger.info(f"Retrying {len(failed_ids)} failed dataset removals...")
        retry_failed = []
        for dataset_id in tqdm(failed_ids, desc="Retrying failed datasets", unit="dataset"):
            try:
                dataset_id_int = int(dataset_id)
                remove_entire_dataset_from_database(dataset_id_int)
                logger.info(f"✅ Retried and removed dataset {dataset_id_int}")
                success_ids.append(dataset_id_int)
            except Exception as e:
                logger.error(f"❌ Second attempt failed for dataset {dataset_id}: {e}")
                retry_failed.append(dataset_id)
        failed_ids = retry_failed

    # --- Summary report ---
    print("\n" + "=" * 80)
    print("🧾  Dataset Removal Summary")
    print("=" * 80)
    print(f"✅  Successfully removed: {len(success_ids)} dataset(s)")
    if success_ids:
        print(f"    IDs: {', '.join(map(str, success_ids))}")
    print(f"❌  Failed to remove: {len(failed_ids)} dataset(s)")
    if failed_ids:
        print(f"    IDs: {', '.join(map(str, failed_ids))}")
    print("=" * 80 + "\n")

    logger.info(
        f"Removal complete. {len(success_ids)} succeeded, {len(failed_ids)} failed."
    )
