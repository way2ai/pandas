import React, { useState } from 'react';

interface VirtualListProps<T> {
    items: T[];
    itemHeight: number;
    containerHeight: number;
    renderItem: (item: T, index: number) => React.ReactNode;
}

export function VirtualList<T>({
    items,
    itemHeight,
    containerHeight,
    renderItem,
}: VirtualListProps<T>) {
    // 记录滚动条距离顶部的距离
    const [scrollTop, setScrollTop] = useState(0);

    // 1.计算容器能装下几条数据（向上取整）
    const visibleCount = Math.ceil(containerHeight / itemHeight);

    // 2. 计算可视区域起始索引
    const startIndex = Math.floor(scrollTop / itemHeight);

    // 3. 计算可视区域结束索引(+2防止快速滚动出现白屏)
    const endIndex = Math.min(items.length, startIndex + visibleCount + 2);

    // 4. 截取需要渲染的数据片段
    const visibleItems = items.slice(startIndex, endIndex);

    // 5. 计算整个列表的总高度
    const totalHeight = items.length * itemHeight;

    // 6. 计算可视区域列表的向下偏移量
    const offsetY = startIndex * itemHeight;

    // 监听滚动事件
    const handleScroll = (e: React.UIEvent<HTMLDivElement>) => {
        setScrollTop(e.currentTarget.scrollTop);
    };

    return (
        <div onScroll={handleScroll} style={{
            height: containerHeight,
            overflowY: 'auto',
            border: '1px solid #ccc',
            position: 'relative'
            }}>
                <div style={{ height: totalHeight, position: 'relative' }}>
                    <div style ={{
                        position: 'absolute',
                        top: 0,
                        left: 0,
                        right: 0,
                        transform: `translateY(${offsetY}px)`
                    }}>
                        {visibleItems.map((item, index) => {
                            const realIndex = startIndex + index;
                            return (
                                <div
                                key={realIndex}
                                style={{
                                    height: itemHeight,
                                    boxSizing: 'border-box',
                                    borderBottom: '1px solid #eee',
                                    display: 'flex',
                                    alignItems: 'center',
                                    padding: '0 12px'
                                }}
                                >
                                    {renderItem(item, realIndex)}
                                </div>
                            );
                        })}
                    </div>
                </div>
        </div>
    );
}

// 生成 1 万条模拟数据
const bigData = Array.from({ length: 10000 }, (_, i) => ({
  id: i,
  title: `这是第 ${i + 1} 条测试数据`,
}));

export default function VirtualListPage() {
  return (
    <div style={{ padding: 20 }}>
      <h3>10,000 条数据虚拟列表</h3>
      <VirtualList
        items={bigData}
        itemHeight={50}
        containerHeight={400}
        renderItem={(item) => <span>{item.title}</span>}
      />
    </div>
  );
}