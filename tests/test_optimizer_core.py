import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.optimizer.core import optimize_basket

# ==========================================
# MOCK DATA & TESTS
# ==========================================
if __name__ == "__main__":

    available_stores = ["rami_levy", "shufersal", "yochananof"]

    # Scenario 1: The gap in item prices is larger than the 30 NIS delivery fee.
    # Splitting the cart should be mathematically optimal.
    pricing_matrix_split_optimal = {
        "Huggies Size 4": {"rami_levy": 90.0, "shufersal": 50.0, "yochananof": 85.0}, # Shufersal is 40 NIS cheaper
        "Chicken Breast 1kg": {"rami_levy": 35.0, "shufersal": 75.0, "yochananof": 40.0}, # Rami Levy is 40 NIS cheaper
        "Milk 3%": {"rami_levy": 6.80, "shufersal": 6.80, "yochananof": 6.80}
    }

    items = ["Huggies Size 4", "Chicken Breast 1kg", "Milk 3%"]

    print("\n--- TEST 1: SPLIT OPTIMAL ---")
    result_split = optimize_basket(items, available_stores, pricing_matrix_split_optimal)
    print(json.dumps(result_split, indent=2, ensure_ascii=False))

    # Scenario 2: The gap in prices is small (e.g., 10 NIS).
    # Paying a second 30 NIS delivery fee is a net loss. The algorithm should pick a single store.
    pricing_matrix_single_optimal = {
        "Huggies Size 4": {"rami_levy": 55.0, "shufersal": 50.0, "yochananof": 54.0}, # Shufersal is only 5 NIS cheaper
        "Chicken Breast 1kg": {"rami_levy": 35.0, "shufersal": 40.0, "yochananof": 38.0}, # Rami Levy is only 5 NIS cheaper
        "Milk 3%": {"rami_levy": 6.80, "shufersal": 6.80, "yochananof": 6.80}
    }

    print("\n--- TEST 2: TIE CHOOSES THE FIRST ---")
    result_single = optimize_basket(items, available_stores, pricing_matrix_single_optimal)
    print(json.dumps(result_single, indent=2, ensure_ascii=False))

    # Scenario 3: Missing Items
    # Yochananof is the only store that carries a specific specialty item.
    pricing_matrix_missing_item = {
        "Huggies Size 4": {"rami_levy": 60.0, "shufersal": 50.0, "yochananof": 90.0}, # Shufersal is 40 NIS cheaper than Yochananof
        "Chicken Breast 1kg": {"rami_levy": 35.0, "shufersal": 40.0, "yochananof": 40.0},
        "Specialty Gluten Free Pasta": {"rami_levy": math.inf, "shufersal": math.inf, "yochananof": 15.0}
    }
    items_with_specialty = ["Huggies Size 4", "Chicken Breast 1kg", "Specialty Gluten Free Pasta"]

    print("\n--- TEST 3: FORCED SPLIT DUE TO INVENTORY ---")
    result_missing = optimize_basket(items_with_specialty, available_stores, pricing_matrix_missing_item)
    print(json.dumps(result_missing, indent=2, ensure_ascii=False))
