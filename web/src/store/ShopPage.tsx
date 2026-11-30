import { useCartStore } from './CartStore';

export function ShopPage() {
    const items = useCartStore((state) => state.items);
    const addItem = useCartStore((state) => state.addItem);
    const clearCart = useCartStore((state) => state.clearCart);
    const getTotalPrice = useCartStore((state) => state.getTotalPrice);

    const handleBuyApple = () => {
        addItem({ id: 1, name: "apple", price: 10});
    };

    return (
        <>
            <button onClick={handleBuyApple}>
                加购一个苹果
            </button>
            <button onClick={clearCart}>
                清空购物车
            </button>

            <p>商品数量：{items.length}</p>
            <p>折后总价：{getTotalPrice()} 元</p>
        </>
    )
};