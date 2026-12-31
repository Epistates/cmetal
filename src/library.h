#pragma once
#include "core.h"

// Deterministic Darwin static libraries. All inputs here are Mach-O
// objects from the preceding compiler passes, with known export ranges.
namespace mc {
namespace library {

enum : uint { Header = 60, Magic = 8, TocName = 20, Counts = Magic + Header + TocName,
              Pairs = Counts + 4 };
struct Member {
    uint offset, nameBytes, objectBytes;
    uint symbols, strings, end; // absolute offsets in the member buffer
    uint first, count, nameBase, used, imports;
};
struct Name {
    uint text, length, member, local;
};
struct Order {
    uint index, width;
};
struct Plan {
    uint members, names, limit, strings, table, error;
    Counter duplicates;
};

inline void decimal(DEV uchar *dst, uint n) {
    uint divisor = 1;
    while (n / divisor >= 10) divisor *= 10;
    do {
        *dst++ = uchar('0' + n / divisor);
        n %= divisor;
        divisor /= 10;
    } while (divisor);
}

// #1/ names have a zero-padded inline spelling. Four extra bytes after
// rounding the spelling to eight restore alignment after each ar_hdr.
inline void header(DEV uchar *dst, uint name, uint data, bool index) {
    for (uint j = 0; j < Header - 2; ++j) dst[j] = ' ';
    dst[0] = '#';
    dst[1] = '1';
    dst[2] = '/';
    decimal(dst + 3, name);
    dst[16] = dst[28] = dst[34] = '0';
    decimal(dst + 40, index ? 100644 : 644);
    decimal(dst + 48, name + data);
    dst[58] = 96;
    dst[59] = '\n';
}

inline void indexMember(DEV Member &m, DEV uchar *payload, DEV Name *names, DEV Order *order, uint member) {
    if (!m.imports) header(payload + m.offset, m.nameBytes, alignTo(m.objectBytes, 8), false);
    uint used = 0;
    for (uint j = 0; j < m.count; ++j) {
        // nlist_64.n_un.n_strx points into this object's string table.
        DEV const uchar *s = payload + m.symbols + j * 16;
        uint start = s[0] | (uint(s[1]) << 8) | (uint(s[2]) << 16) | (uint(s[3]) << 24);
        uint type = s[4] & 15;
        if (start >= m.end - m.strings || (type != 15 && !(m.imports && type == 1))) {
            m.used = None;
            return;
        }
        start += m.strings;
        uint end = start;
        while (end < m.end && payload[end]) ++end;
        if (end == m.end || end == start) { m.used = None; return; }
        uint bytes = end - start + 1;
        if (bytes > m.end - m.strings - used) { m.used = None; return; }
        names[m.first + j] = Name{start, bytes, member, used};
        order[m.first + j] = Order{m.first + j, 1};
        used += bytes;
    }
    m.used = used;
}

inline void layout(DEV Plan *plan, DEV Member *members) {
    uint n = 0;
    for (uint i = 0; i < plan->members; ++i) {
        DEV Member &m = members[i];
        if (m.used == None) { plan->error = i + 1; return; }
        m.nameBase = n;
        n += m.used;
    }
    plan->strings = n;
    plan->table = Pairs + 8 * plan->names + 4 + alignTo(n, 8);
    if (plan->table > plan->limit) plan->error = None;
}

inline int compare(DEV const uchar *payload, Name a, Name b) {
    // indexMember validated both terminators. The bytes have unsigned
    // order, independent of the source language's signed-char setting.
    for (uint j = 0; ; ++j) {
        uint x = payload[a.text + j], y = payload[b.text + j];
        if (x != y) return int(x) - int(y);
        if (!x) return 0;
    }
}

// Merge adjacent sorted runs. Each lane finds its rank in the other
// run and owns exactly one destination. Source order breaks equal keys.
// A duplicate external requires Darwin's member-ordered table instead.
inline void merge(DEV Plan *plan, DEV const uchar *payload, DEV const Name *names,
                  DEV const Order *src, DEV Order *dst, uint i) {
    if (plan->error) return;
    Order key = src[i];
    uint width = key.width, base = i & ~(width - 1), other = base ^ width;
    uint first = other, last = other + width;
    if (last > plan->names) last = plan->names;
    while (first < last) {
        uint mid = first + (last - first) / 2;
        uint probe = src[mid].index;
        int cmp = compare(payload, names[probe], names[key.index]);
        if (!cmp) {
#ifdef __METAL_VERSION__
            metal::atomic_store_explicit(&plan->duplicates, 1u, metal::memory_order_relaxed);
#else
            plan->duplicates = 1;
#endif
        }
        if (cmp < 0 || (!cmp && probe < key.index)) first = mid + 1;
        else last = mid;
    }
    uint rank = (base & ~width) + (i - base) + (first - other);
    dst[rank] = Order{key.index, width * 2};
}

inline void pack(DEV Plan *plan, DEV const Member *members, DEV const uchar *payload,
                 DEV const Name *names, DEV const Order *order, DEV uint *out, uint i) {
    if (plan->error) return;
#ifdef __METAL_VERSION__
    bool sorted = !metal::atomic_load_explicit(&plan->duplicates, metal::memory_order_relaxed);
#else
    bool sorted = !plan->duplicates;
#endif
    DEV uchar *bytes = reinterpret_cast<DEV uchar *>(out);
    uint strings = Pairs + 8 * plan->names + 4;
    if (!i) {
        for (uint j = 0; j < Magic; ++j) bytes[j] = "!<arch>\n"[j];
        header(bytes + Magic, TocName, plan->table - Counts, true);
        uint n = sorted ? 16 : 9;
        for (uint j = 0; j < TocName; ++j)
            bytes[Magic + Header + j] = j < n ? uchar("__.SYMDEF SORTED"[j]) : 0;
        out[Counts / 4] = 8 * plan->names;
        out[strings / 4 - 1] = plan->table - strings;
        for (uint j = strings + plan->strings; j < plan->table; ++j) bytes[j] = 0;
    }
    if (i >= plan->names) return;
    Name name = names[sorted ? order[i].index : i];
    Member m = members[name.member];
    uint pos = m.nameBase + name.local;
    // String order follows the objects even when ranlib pairs are sorted.
    out[Pairs / 4 + 2 * i] = pos;
    out[Pairs / 4 + 2 * i + 1] = plan->table + m.offset;
    for (uint j = 0; j < name.length; ++j) bytes[strings + pos + j] = payload[name.text + j];
}

} // namespace library
} // namespace mc
