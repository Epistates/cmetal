#pragma once
#include "partial.h"

// dyld's path-compressed export trie. The partial linker has already sorted
// external definitions by name. Insert each spelling immediately after its
// predecessor, without recursion or a stack proportional to the key length.
namespace mc {
namespace exports {

enum : uint { Interior = None };
struct Node {
    uint name, depth, parent, first, next, count;
    uint value, flags, offset;
};
struct Tree {
    uint count, last, size;
};
inline uchar byte(DEV const uchar *strings, uint name, uint pos) {
    return name == None ? uchar("__mh_execute_header"[pos]) : strings[name + pos];
}
inline int compareHeader(DEV const uchar *str) {
    for (uint i = 0;; ++i) {
        int diff = int(str[i]) - int("__mh_execute_header"[i]);
        if (diff || !str[i]) return diff;
    }
}
inline void begin(DEV Tree &tree, DEV Node *nodes) {
    tree = Tree{1, 0, 0};
    nodes[0] = Node{0, 0, 0, 0, 0, 0, 0, Interior, 0};
}
inline bool insert(DEV Tree &t, DEV Node *nodes, DEV const uchar *strings,
                   uint name, uint value, uint flags) {
    uint shared = 0, at = t.last;
    if (at) {
        uint prev = nodes[at].name;
        while (shared < nodes[at].depth && byte(strings, prev, shared) == byte(strings, name, shared))
            ++shared;
        uint child = 0;
        while (nodes[at].depth > shared) {
            child = at;
            at = nodes[at].parent;
        }
        if (nodes[at].depth < shared) {
            // The most recently inserted edge is the first child. Split
            // that edge at the end of the common prefix of the two keys.
            if (!child || nodes[at].first != child) return false;
            uint middle = t.count++;
            nodes[middle] = Node{prev, shared, at, child, nodes[child].next, 1, 0, Interior, 0};
            nodes[at].first = middle;
            nodes[child].next = 0;
            nodes[child].parent = middle;
            at = middle;
        }
    }
    uint depth = shared;
    while (byte(strings, name, depth)) ++depth;
    if (depth == shared || nodes[at].count == 255) return false;
    uint id = t.count++;
    nodes[id] = Node{name, depth, at, 0, nodes[at].first, 0, value, flags, 0};
    nodes[at].first = id;
    ++nodes[at].count;
    t.last = id;
    return true;
}

inline uint length(uint n) {
    return n < 128 ? 1 : n < 16384 ? 2 : n < (1u << 21) ? 3 : n < (1u << 28) ? 4 : 5;
}
inline uint uleb(DEV uchar *out, uint pos, uint n) {
    while (n >= 128) {
        out[pos++] = uchar(n | 128);
        n >>= 7;
    }
    out[pos++] = uchar(n);
    return pos;
}
inline uint payload(Node n) { return n.flags == Interior ? 0 : 1 + length(n.value); }

inline bool layout(DEV Tree &t, DEV Node *nodes) {
    // Restore sorted sibling order, then find the exact width of every
    // relative offset. Offsets only increase when a ULEB grows.
    for (uint i = 0; i < t.count; ++i) {
        uint head = 0, child = nodes[i].first;
        while (child) {
            uint next = nodes[child].next;
            nodes[child].next = head;
            head = child;
            child = next;
        }
        nodes[i].first = head;
    }
    for (uint pass = 0; pass < 32; ++pass) {
        uint pos = 0;
        bool changed = false;
        for (uint i = 0; i < t.count; ++i) {
            Node n = nodes[i];
            if (n.offset != pos) changed = true;
            nodes[i].offset = pos;
            pos += 2 + payload(n);
            for (uint c = n.first; c; c = nodes[c].next)
                pos += nodes[c].depth - n.depth + 1 + length(nodes[c].offset);
        }
        if (!changed) {
            t.size = pos;
            return true;
        }
    }
    return false;
}

inline void write(DEV const Node *nodes, DEV const uchar *strings, DEV uchar *out, uint id) {
    Node n = nodes[id];
    uint pos = n.offset;
    out[pos++] = uchar(payload(n));
    if (n.flags != Interior) {
        out[pos++] = uchar(n.flags);
        pos = uleb(out, pos, n.value);
    }
    out[pos++] = uchar(n.count);
    for (uint i = n.first; i; i = nodes[i].next) {
        Node child = nodes[i];
        for (uint j = n.depth; j < child.depth; ++j) out[pos++] = byte(strings, child.name, j);
        out[pos++] = 0;
        pos = uleb(out, pos, child.offset);
    }
}

} // namespace exports
} // namespace mc
