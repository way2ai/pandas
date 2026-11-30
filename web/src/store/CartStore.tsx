import { create } from 'zustand';

interface Product {
    id: number;
    name: string;
    price: number;
}

interface CartStore {
    items: Product[];
    discount: number;
    addItem: (product: Product) => void;
    clearCart: () => void;
    getTotalPrice: () => number;
}

export const useCartStore = create<CartStore>((set, get) => {
    return {
        items: [],
        discount: 0.9,

        addItem: (product: Product) => {
            set((state) => {
                return {
                    items: [...state.items, product]
                }
            })
        },
        clearCart: () => {
            set({ items: [] });
        },
        getTotalPrice: () => {
            const currentState = get();
            const items = currentState.items;
            const discount = currentState.discount;

            let sum = 0;
            for (const item of items) {
                sum += item.price;
            }

            return sum * discount;
        }
    }
});