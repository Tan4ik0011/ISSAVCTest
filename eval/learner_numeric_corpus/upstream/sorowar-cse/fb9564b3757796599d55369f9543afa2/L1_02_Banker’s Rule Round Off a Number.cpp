#include<bits/stdc++.h>
using namespace std;
// C201032 - Sorowar Mahabub

void round_off(double number, int n)
{
    // Get the decimal places.
    int decimal_places = n - 1;

    // Get the truncated number.
    double truncated_number = floor(number * pow(10, decimal_places));

    // Get the next number.
    double next_number = truncated_number + 1;

    // Check the (n+1)th significant digit.
    int next_digit = (int) (number * pow(10, decimal_places + 1)) % 10;

    // Round the number.
    if (next_digit < 5)
    {
        // Round down.
        cout << "Rounded Number is: " << truncated_number / pow(10, decimal_places) << endl;
    }
    else if (next_digit == 5 && (int)truncated_number % 2 == 0)
    {
        // Round down, since truncated_number is even.
        cout << "Rounded Number is: " << truncated_number / pow(10, decimal_places) << endl;
    }
    else
    {
        // Round up.
        cout << "Rounded Number is: " << next_number / pow(10, decimal_places) << endl;
    }
}

int main()
{
    // The number to be rounded off.
    double number;
    // The number of significant figures.
    int n;

    cout << "Enter the number and Nth significant value: ";
    cin >> number >> n;
    // Round off the number.
    round_off(number, n-1);

    return 0;
}
