int puts(const char *text);

typedef char ItemName[12];
typedef unsigned int Quantity;

typedef struct Item {
    ItemName name;
    Quantity stock;
    unsigned short minimum;
} Item;

static Item inventory[] = {
    {"pencils", 6, 4},
    {"markers", 3, 3},
    {"paper", 1, 5},
};

static Item afterSale(Item item, Quantity quantity) {
    if (quantity <= item.stock) item.stock -= quantity;
    return item;
}

int main(void) {
    inventory[1] = afterSale(inventory[1], 1U);
    puts("Reorder");
    for (unsigned long i = 0, count = sizeof inventory / sizeof inventory[0]; i < count; ++i) {
        if (inventory[i].stock < inventory[i].minimum) puts(inventory[i].name);
    }
    return 0;
}
