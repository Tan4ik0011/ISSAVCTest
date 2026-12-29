#include<bits/stdc++.h>
using namespace std;
// C201032 - Sorowar Mahabub

const double EPSILON = 1e-9; // The desired precision

// Function to calculate the value of the polynomial equation x^3 - 6x + 4
double polynomial(double x)
{
    return x * x * x - 6 * x + 4;
}

// Function to calculate the derivative of the polynomial equation
double derivative(double x)
{
    return 3 * x * x - 6;
}

// Function to find the root using the Newton-Raphson method
double findRoot(double x0)
{
    double x = x0;
    while (true)
    {
        double xNext = x - polynomial(x) / derivative(x);
        if (fabs(xNext - x) < EPSILON)
        {
            return xNext;
        }
        x = xNext;
    }
}

int main()
{
    vector<double> roots;

    // Find the roots using the Newton-Raphson method for x values in the range [-1000, 1000]
    for (int x0 = -1000; x0 <= 1000; x0++)
    {
        double root = findRoot(x0);
        roots.push_back(root);
    }

    // Output the roots correct to 3 decimal places
    for (int i = 0; i < roots.size(); i++)
    {
        cout << "Root- " << i+1 << endl;
        cout.precision(3);
        cout << fixed << roots[i] << endl;
    }

    return 0;
}
