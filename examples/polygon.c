#include <math.h>
#include <stddef.h>
#include <stdio.h>

typedef struct { double x, y; } Point;
typedef struct { double matrix[2][2]; Point shift; } Transform;
typedef struct { double area, perimeter; } Metrics;
typedef Point (*Map)(Point, const Transform *);

static Point project(Point p, const Transform *t) {
    const double (*m)[2] = t->matrix;
    return (Point){
        m[0][0] * p.x + m[0][1] * p.y + t->shift.x,
        m[1][0] * p.x + m[1][1] * p.y + t->shift.y
    };
}

static Metrics measure(size_t n, const Point vertices[static n], Map map, const Transform *t) {
    Point path[n];
    for (size_t i = 0; i < n; ++i)
        path[i] = map(vertices[i], t);

    // Close the path by starting with the edge from the last vertex to the first.
    Metrics result = {0};
    Point a = path[n - 1];
    for (size_t i = 0; i < n; ++i) {
        Point b = path[i];
        result.area += a.x * b.y - b.x * a.y;
        result.perimeter += hypot(b.x - a.x, b.y - a.y);
        a = b;
    }
    result.area = fabs(result.area) * 0.5;
    return result;
}

int main(void) {
    const Point triangle[] = {{0, 0}, {.x = 3}, {.y = 4}};
    const Transform t = {.matrix = {{0, -2}, {2, 0}}, .shift = {5, -1}};
    size_t n = sizeof triangle / sizeof triangle[0];
    Metrics result = measure(n, triangle, project, &t);
    printf("area %.1f  perimeter %.1f\n", result.area, result.perimeter);
    return 0;
}
