#include<bits/stdc++.h>
using namespace std;
// C201032 - Sorowar Mahabub


#define   f(x)   x*x*x*x*x + 3*(x*x) - 10
#define   g(x)   sqrt( 10/((x*x*x)-3) )

// Write a program to find the root of the equation x^5 + 3x^2 - 10 = 0, correct to 3 decimal places, by the using fixed point method.
int main()
{
    float x0,x1,e=1;
    cout<< "input the initial guess:";
    cin>>x0;
    while(e>0.005)
    {
        x1=g(x0);//working formula
        e=fabs((x1-x0)/x1);
        x0=x1;
    }
    cout<< "\nthe root of the equation ="<<x0;
    return 0;
}
