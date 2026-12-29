#include<bits/stdc++.h>
using namespace std;
// C201032 - Sorowar Mahabub

// Function to perform synthetic division
vector<int> syntheticDivision(const vector<int>& coefficients, int root)
{
    vector<int> quotient;
    int n = coefficients.size() - 1;
    int temp = coefficients[0];

    for (int i = 1; i < n; i++)
    {
        quotient.push_back(temp);
        temp = coefficients[i] + (temp * root);
    }

    quotient.push_back(temp);

    return quotient;
}

int main()
{
    int n;
    cout << "Enter the degree of the polynomial: ";
    cin >> n;

    vector<int> coefficients(n + 1);
    cout << "Enter the coefficients of the polynomial from lowest degree to highest degree: ";
    for (int i = 0; i <= n; i++)
        cin >> coefficients[i];

    int root;
    cout << "Enter the root value (x): ";
    cin >> root;

    vector<int> quotient = syntheticDivision(coefficients, root);

    // Output the quotient polynomial
    cout << "q(x):";
    for (int i = 0; i < quotient.size(); i++)
        cout << " " << quotient[i];

    cout << endl;

    return 0;
}
