def shipping_cost(weight_kg):
    if weight_kg <= 1:
        return 4.9
    return 4.9 + (weight_kg - 1) * 1.5
