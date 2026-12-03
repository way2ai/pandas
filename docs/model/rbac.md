~~~mermaid
erDiagram
    users ||--o{ user_roles : "拥有"
    roles ||--o{ user_roles : "分配给"
    roles ||--o{ role_permissions : "包含"
    permissions ||--o{ role_permissions : "授予"

    users {
        uuid id PK
        string email UK
        string name
        string password_hash
        bool is_active
        datetime created_at
    }
    roles {
        uuid id PK
        string name UK
        string description
    }
    permissions {
        uuid id PK
        string resource
        string action
        string description
    }
    user_roles {
        uuid user_id PK, FK
        uuid role_id PK, FK
    }
    role_permissions {
        uuid role_id PK, FK
        uuid permission_id PK, FK
    }
~~~

说明：
约束：permissions(resource, action) 联合唯一

UUID vs 自增：
uuid不可预测，分布式友好，不暴露数据量，占用更大
自增：索引快，占用小
选择 UUID 是为了不可预测，不暴露数据量

RBAC 中，选择 CASCADE（关联表的行没有独立意义，所以随任一端删除）