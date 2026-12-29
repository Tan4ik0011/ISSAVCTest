// Write a program in C++ to evaluate a polynomial f(x) = x^3- 2x^2 + 5x + 10  by using Horner's rule, when x = 5.

#include <iostream>
using namespace std;

// returns value of poly[0]x(n-1) + poly[1]x(n-2) + .. + poly[n-1]
int horner(int poly[], int n, int x)
{
    int result = poly[0]; // Initialize result
    //poly[] = {    0,      1,      2,         3}
    //poly[] = {    1,     -2,      5,      10}

    // Evaluate value of polynomial using Horner's method
    for (int i=1; i<n; i++)
        result = result*x + poly[i];
    //  For i= 1, result = 1*5 + (-2) = 3
    //  For i= 2, result = 3*5 + 5 = 20
    //  For i= 3, result = 20*5 + 10= 110

    return result;
}

int main()
{
    // f(x)=x^3 −2x^2+5x+10
    int poly[] = {1, -2, 5, 10};
    int x = 5;
    int n = sizeof(poly)/sizeof(poly[0]);
    cout << "Value of the given polynomial is- " << horner(poly, n, x);
    return 0;
}
